"""SQLiteStateStore（URL管理・JSON双方向同期・ジョブ排他制御）のテスト。"""

import json

import pytest

from storage import DuplicateUrlError, InvalidUrlError, ScanAlreadyRunningError, SQLiteStateStore


def test_import_from_json_if_empty_imports_valid_records_only_once(tmp_path):
    store = SQLiteStateStore(tmp_path / "state.db")
    json_path = tmp_path / "cheacker_url.json"
    json_path.write_text(
        json.dumps(
            [
                {
                    "url": "https://example.com/news",
                    "result_vl": "abc",
                    "css_selector_list": ["main", "article"],
                    "web_page_type": "plane",
                    "image_filename": "shot.png",
                },
                {"url": "javascript:alert(1)"},
                {"url": "https://example.com/news"},  # 重複
            ]
        ),
        encoding="utf-8",
    )

    first = store.import_urls_from_json_if_empty("jav", json_path)
    second = store.import_urls_from_json_if_empty("jav", json_path)

    assert first == 1
    assert second == 0
    rows = store.list_urls("jav")
    assert len(rows) == 1
    assert rows[0]["url"] == "https://example.com/news"
    assert rows[0]["css_selector_list"] == ["main", "article"]
    assert rows[0]["image_filename"] == "shot.png"


def test_add_delete_and_export_urls_roundtrip(tmp_path):
    store = SQLiteStateStore(tmp_path / "state.db")
    created = store.add_url("jav", "  https://example.com/a  ")
    assert created["url"] == "https://example.com/a"

    with pytest.raises(DuplicateUrlError):
        store.add_url("jav", "https://example.com/a")

    with pytest.raises(InvalidUrlError):
        store.add_url("jav", "ftp://example.com/bad")

    with pytest.raises(InvalidUrlError):
        store.add_url("jav", "https://example.com/\nnewline")

    json_path = tmp_path / "out" / "cheacker_url.json"
    store.export_urls_to_json("jav", json_path)
    exported = json.loads(json_path.read_text(encoding="utf-8"))
    assert len(exported) == 1
    assert exported[0]["url"] == "https://example.com/a"

    assert store.delete_url("jav", "https://example.com/a") is True
    assert store.delete_url("jav", "https://example.com/a") is False
    assert store.list_urls("jav") == []


def test_sync_urls_from_json_updates_state_from_scan_result(tmp_path):
    store = SQLiteStateStore(tmp_path / "state.db")
    store.add_url("jav", "https://example.com/old")
    json_path = tmp_path / "cheacker_url.json"
    json_path.write_text(
        json.dumps(
            [
                {
                    "url": "https://example.com/old",
                    "result_vl": "newhash",
                    "css_selector_list": ["section.feed"],
                    "web_page_type": "plane",
                    "updated_datetime": "2026-11-29T00:00:00Z",
                }
            ]
        ),
        encoding="utf-8",
    )

    synced = store.sync_urls_from_json("jav", json_path)
    assert len(synced) == 1
    assert synced[0]["result_vl"] == "newhash"
    assert synced[0]["css_selector_list"] == ["section.feed"]


def test_try_create_running_job_enforces_single_active_job_per_profile(tmp_path):
    store = SQLiteStateStore(tmp_path / "state.db")
    job1 = store.try_create_running_job("jav", trigger_source="web")
    assert job1["status"] == "running"

    with pytest.raises(ScanAlreadyRunningError) as exc_info:
        store.try_create_running_job("jav", trigger_source="web")
    assert exc_info.value.job_id == job1["id"]

    # 別プロファイルは並行実行できる
    other = store.try_create_running_job("other", trigger_source="web")
    assert other["profile"] == "other"

    finished = store.finish_job(job1["id"], status="succeeded", exit_code=0, summary={"url_count": 2})
    assert finished is not None
    assert finished["status"] == "succeeded"
    assert finished["summary"] == {"url_count": 2}

    # 終了後は再度ジョブを開始できる
    job2 = store.try_create_running_job("jav", trigger_source="web")
    assert job2["id"] != job1["id"]
    assert len(store.list_jobs("jav")) == 2


def test_fail_interrupted_jobs_recovers_running_and_queued_jobs(tmp_path):
    store = SQLiteStateStore(tmp_path / "state.db")
    running = store.try_create_running_job("jav", trigger_source="web")
    with store._connect() as conn:
        conn.execute(
            "INSERT INTO scan_jobs (id, profile, status, trigger_source, started_at) VALUES (?, ?, 'queued', 'web', ?)",
            ("queued-job-1", "other", "2026-11-29T00:00:00Z"),
        )
    done = store.try_create_running_job("doneprof", trigger_source="web")
    store.finish_job(done["id"], status="succeeded", exit_code=0)

    recovered_count = store.fail_interrupted_jobs()
    assert recovered_count == 2

    assert store.get_job(running["id"])["status"] == "failed"
    assert store.get_job("queued-job-1")["status"] == "failed"
    assert store.get_job(done["id"])["status"] == "succeeded"

    # リカバリ後は同じプロファイルで再実行できる
    restarted = store.try_create_running_job("jav", trigger_source="web")
    assert restarted["status"] == "running"
