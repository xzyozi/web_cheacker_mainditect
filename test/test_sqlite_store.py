"""SQLiteStateStore（URL管理・JSON双方向同期・ジョブ排他制御）のテスト。"""

import json
import threading

import pytest

from storage import (
    DuplicateUrlError,
    InvalidUrlError,
    ScanAlreadyRunningError,
    SQLiteStateStore,
    UrlFileUnreadableError,
)


def _write_url_file(path, records):
    path.write_text(json.dumps(records), encoding="utf-8")
    return path


def test_import_url_file_once_imports_valid_records_and_renames_the_file(tmp_path):
    store = SQLiteStateStore(tmp_path / "state.db")
    json_path = _write_url_file(
        tmp_path / "cheacker_url.json",
        [
            {
                "url": "https://example.com/news",
                "result_vl": "abc",
                "css_selector_list": ["main", "article"],
                "web_page_type": "plane",
                "image_filename": "shot.png",
            },
            {"url": "javascript:alert(1)"},
            "not-an-object",
            {"url": "https://example.com/news"},  # 重複
        ],
    )

    first = store.import_url_file_once("jav", json_path)

    assert first.status == "imported"
    assert (first.inserted, first.kept, first.skipped_invalid) == (1, 1, 2)
    assert first.renamed_to == tmp_path / "cheacker_url.json.imported"
    assert not json_path.exists() and first.renamed_to.is_file()
    rows = store.list_urls("jav")
    assert [r["url"] for r in rows] == ["https://example.com/news"]
    assert rows[0]["css_selector_list"] == ["main", "article"]
    assert rows[0]["image_filename"] == "shot.png"

    # 取り込んだあとは読まない。ファイルが現れても、取り込み済みとして何も変えない
    _write_url_file(json_path, [{"url": "https://example.com/other"}])
    second = store.import_url_file_once("jav", json_path)
    assert second.status == "already_imported"
    assert [r["url"] for r in store.list_urls("jav")] == ["https://example.com/news"]
    assert json_path.exists()


def test_import_url_file_once_without_a_file_is_not_recorded(tmp_path):
    store = SQLiteStateStore(tmp_path / "state.db")
    json_path = tmp_path / "cheacker_url.json"

    assert store.import_url_file_once("jav", json_path).status == "no_file"

    # 記録していないので、あとからファイルが現れれば取り込む
    _write_url_file(json_path, [{"url": "https://example.com/late"}])
    assert store.import_url_file_once("jav", json_path).status == "imported"
    assert [r["url"] for r in store.list_urls("jav")] == ["https://example.com/late"]


def test_import_url_file_once_treats_an_empty_file_as_zero_urls(tmp_path):
    store = SQLiteStateStore(tmp_path / "state.db")
    json_path = tmp_path / "cheacker_url.json"
    json_path.write_text("  \n", encoding="utf-8")

    result = store.import_url_file_once("jav", json_path)

    assert result.status == "imported" and result.inserted == 0
    assert store.list_urls("jav") == []


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        ("{not json", "JSON として不正"),
        ('{"url": "https://example.com"}', "配列ではない"),
        (b"\xff\xfe\x00", "読み込みに失敗"),
    ],
)
def test_import_url_file_once_refuses_unreadable_file_and_changes_nothing(tmp_path, content, reason):
    store = SQLiteStateStore(tmp_path / "state.db")
    store.add_url("jav", "https://example.com/existing")
    json_path = tmp_path / "cheacker_url.json"
    if isinstance(content, bytes):
        json_path.write_bytes(content)
    else:
        json_path.write_text(content, encoding="utf-8")

    with pytest.raises(UrlFileUnreadableError) as excinfo:
        store.import_url_file_once("jav", json_path)

    assert reason in excinfo.value.reason
    assert excinfo.value.exit_code == 81
    assert json_path.exists()
    assert [r["url"] for r in store.list_urls("jav")] == ["https://example.com/existing"]
    # 直したあとは、取り込める
    _write_url_file(json_path, [{"url": "https://example.com/fixed"}])
    assert store.import_url_file_once("jav", json_path).status == "imported"
    assert sorted(r["url"] for r in store.list_urls("jav")) == [
        "https://example.com/existing",
        "https://example.com/fixed",
    ]


def test_import_url_file_once_merges_with_rows_already_in_the_database(tmp_path):
    """DB に行があるプロファイルでは、DB にない URL を足し、同じ URL は run_code が新しい側の内容を残す。"""
    store = SQLiteStateStore(tmp_path / "state.db")
    for url in ("https://example.com/db-newer", "https://example.com/file-newer", "https://example.com/db-only"):
        created = store.add_url("jav", url)
        store.update_scan_results(
            "jav",
            [{"id": created["id"], "run_code": "2026-12-02T00:00:00Z", "result_vl": "from-db"}],
        )
    json_path = _write_url_file(
        tmp_path / "cheacker_url.json",
        [
            {"url": "https://example.com/db-newer", "run_code": "2026-12-01T00:00:00Z", "result_vl": "from-file"},
            {"url": "https://example.com/file-newer", "run_code": "2026-12-03T00:00:00Z", "result_vl": "from-file"},
            {"url": "https://example.com/file-only", "run_code": "2026-12-01T00:00:00Z", "result_vl": "from-file"},
        ],
    )

    result = store.import_url_file_once("jav", json_path)

    assert (result.inserted, result.updated, result.kept) == (1, 1, 1)
    by_url = {r["url"]: r["result_vl"] for r in store.list_urls("jav")}
    assert by_url == {
        "https://example.com/db-newer": "from-db",
        "https://example.com/file-newer": "from-file",
        "https://example.com/db-only": "from-db",
        "https://example.com/file-only": "from-file",
    }


def test_import_url_file_once_keeps_numbered_imported_files(tmp_path):
    store = SQLiteStateStore(tmp_path / "state.db")
    (tmp_path / "cheacker_url.json.imported").write_text("older", encoding="utf-8")
    json_path = _write_url_file(tmp_path / "cheacker_url.json", [{"url": "https://example.com/a"}])

    result = store.import_url_file_once("jav", json_path)

    assert result.renamed_to == tmp_path / "cheacker_url.json.imported.1"
    assert (tmp_path / "cheacker_url.json.imported").read_text(encoding="utf-8") == "older"


def test_import_url_file_once_records_once_for_concurrent_callers(tmp_path):
    store = SQLiteStateStore(tmp_path / "state.db")
    json_path = _write_url_file(tmp_path / "cheacker_url.json", [{"url": "https://example.com/a"}])
    results: list = []
    barrier = threading.Barrier(4)

    def _run() -> None:
        barrier.wait()
        results.append(store.import_url_file_once("jav", json_path).status)

    threads = [threading.Thread(target=_run) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert results.count("imported") == 1
    assert [r["url"] for r in store.list_urls("jav")] == ["https://example.com/a"]


def test_add_and_delete_urls(tmp_path):
    store = SQLiteStateStore(tmp_path / "state.db")
    created = store.add_url("jav", "  https://example.com/a  ")
    assert created["url"] == "https://example.com/a"

    with pytest.raises(DuplicateUrlError):
        store.add_url("jav", "https://example.com/a")

    with pytest.raises(InvalidUrlError):
        store.add_url("jav", "ftp://example.com/bad")

    with pytest.raises(InvalidUrlError):
        store.add_url("jav", "https://example.com/\nnewline")

    assert store.delete_url("jav", "https://example.com/a") is True
    assert store.delete_url("jav", "https://example.com/a") is False
    assert store.list_urls("jav") == []


def test_update_scan_results_writes_only_scan_fields_per_row(tmp_path):
    store = SQLiteStateStore(tmp_path / "state.db")
    first = store.add_url("jav", "https://example.com/first")
    second = store.add_url("jav", "https://example.com/second")

    changed = store.update_scan_results(
        "jav",
        [
            {
                "id": first["id"],
                "run_code": "2026-12-03T00:00:00Z",
                "result_vl": "newhash",
                "css_selector_list": ["section.feed"],
                "web_page_type": "plane",
                "updated_datetime": "2026-11-29T00:00:00Z",
                "full_scan_datetime": "2026-12-03T00:00:00Z",
                "image_filename": "a.png",
            }
        ],
    )

    assert changed == 1
    rows = {r["url"]: r for r in store.list_urls("jav")}
    assert rows["https://example.com/first"]["result_vl"] == "newhash"
    assert rows["https://example.com/first"]["css_selector_list"] == ["section.feed"]
    assert rows["https://example.com/first"]["image_filename"] == "a.png"
    # 更新に含まれない行は変わらない
    assert rows["https://example.com/second"]["result_vl"] == ""
    assert rows["https://example.com/second"]["id"] == second["id"]
    assert store.update_scan_results("jav", []) == 0


def test_update_scan_results_keeps_urls_added_and_does_not_revive_deleted_urls(tmp_path):
    """#115: スキャン中に追加された URL は残り、削除された URL は戻らない。"""
    store = SQLiteStateStore(tmp_path / "state.db")
    kept = store.add_url("jav", "https://example.com/kept")
    removed = store.add_url("jav", "https://example.com/removed")

    # スキャンの開始後に、Web で URL の追加と削除が行われる
    store.add_url("jav", "https://example.com/added-during-scan")
    assert store.delete_url("jav", "https://example.com/removed") is True

    changed = store.update_scan_results(
        "jav",
        [{"id": kept["id"], "result_vl": "h1"}, {"id": removed["id"], "result_vl": "h2"}],
    )

    assert changed == 1
    assert [(r["url"], r["result_vl"]) for r in store.list_urls("jav")] == [
        ("https://example.com/kept", "h1"),
        ("https://example.com/added-during-scan", ""),
    ]


def test_update_scan_results_applies_url_change_and_skips_it_on_conflict(tmp_path):
    store = SQLiteStateStore(tmp_path / "state.db")
    page5 = store.add_url("jav", "https://example.com/page5")
    store.add_url("jav", "https://example.com/page6")
    other = store.add_url("jav", "https://example.com/other")

    # 最新ページ追従で URL が変わる
    store.update_scan_results("jav", [{"id": other["id"], "url": "https://example.com/other?page=2", "result_vl": "h"}])
    # 変更先がすでに別の行にある場合は、URL の変更だけをやめ、スキャン結果は残す
    store.update_scan_results("jav", [{"id": page5["id"], "url": "https://example.com/page6", "result_vl": "h5"}])
    # 不正な URL への変更は無視する
    store.update_scan_results("jav", [{"id": page5["id"], "url": "javascript:alert(1)", "result_vl": "h5b"}])

    rows = {r["id"]: r for r in store.list_urls("jav")}
    assert rows[other["id"]]["url"] == "https://example.com/other?page=2"
    assert rows[page5["id"]]["url"] == "https://example.com/page5"
    assert rows[page5["id"]]["result_vl"] == "h5b"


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


def test_relay_room_create_get_and_tenant_isolation(tmp_path):
    store = SQLiteStateStore(tmp_path / "state.db")
    assert store.relay_get_room(None, "room-1") is None

    store.relay_create_room(None, "room-1")
    store.relay_create_room(None, "room-1")  # idempotent
    store.relay_create_room("tenant-a", "room-1")

    default_room = store.relay_get_room(None, "room-1")
    tenant_room = store.relay_get_room("tenant-a", "room-1")
    assert default_room == {
        "controlSeq": 0,
        "control": {"sendFilter": {"mode": "NONE"}, "holderId": None},
        "leaseExpiresAt": None,
        "eventSeq": 0,
    }
    assert tenant_room == default_room

    # tenant-a 更新が default に漏れない
    commit = store.relay_commit_control(
        {
            "room": {"tenantId": "tenant-a", "roomId": "room-1"},
            "expectedControlSeq": 0,
            "expectedHolderId": None,
            "expectedLeaseExpiresAt": None,
            "nextControlSeq": 1,
            "nextControl": {"sendFilter": {"mode": "ALL"}, "holderId": "op-1"},
            "nextLeaseExpiresAt": 5000,
            "now": 1000,
        }
    )
    assert commit == {"ok": True}
    assert store.relay_get_room(None, "room-1")["controlSeq"] == 0
    assert store.relay_get_room("tenant-a", "room-1")["controlSeq"] == 1

    with pytest.raises(ValueError):
        store.relay_create_room(None, "")
    with pytest.raises(ValueError):
        store.relay_create_room("bad\x00tenant", "room-1")


def test_relay_commit_control_cas_conflicts_and_idempotency_expiry(tmp_path):
    store = SQLiteStateStore(tmp_path / "state.db")

    missing = store.relay_commit_control(
        {
            "room": {"roomId": "missing"},
            "expectedControlSeq": 0,
            "expectedHolderId": None,
            "expectedLeaseExpiresAt": None,
            "nextControlSeq": 1,
            "nextControl": {"sendFilter": {"mode": "NONE"}, "holderId": "op-1"},
            "nextLeaseExpiresAt": 2000,
            "now": 1000,
        }
    )
    assert missing == {"ok": False, "reason": "ROOM_NOT_FOUND"}

    store.relay_create_room(None, "room-cas")
    assert store.relay_commit_control(
        {
            "room": {"roomId": "room-cas"},
            "expectedControlSeq": 0,
            "expectedHolderId": None,
            "expectedLeaseExpiresAt": None,
            "nextControlSeq": 1,
            "nextControl": {"sendFilter": {"mode": "TYPES", "types": ["scan"]}, "holderId": "op-1"},
            "nextLeaseExpiresAt": 10_000,
            "idempotency": {"requestId": "req-1", "expiresAt": 5000},
            "now": 1000,
        }
    ) == {"ok": True}

    assert store.relay_get_control_response(None, "room-cas", "req-1", 4999) == 1
    assert store.relay_get_control_response(None, "room-cas", "req-1", 5000) is None

    # expectedControlSeq / expectedHolderId / expectedLeaseExpiresAt 不一致で CONFLICT
    for overrides in (
        {"expectedControlSeq": 0},
        {"expectedHolderId": "other"},
        {"expectedLeaseExpiresAt": 9999},
    ):
        base_payload = {
            "room": {"roomId": "room-cas"},
            "expectedControlSeq": 1,
            "expectedHolderId": "op-1",
            "expectedLeaseExpiresAt": 10_000,
            "nextControlSeq": 2,
            "nextControl": {"sendFilter": {"mode": "NONE"}, "holderId": None},
            "nextLeaseExpiresAt": None,
            "now": 2000,
        }
        base_payload.update(overrides)
        assert store.relay_commit_control(base_payload) == {"ok": False, "reason": "CONFLICT"}


def test_relay_append_events_dedup_and_control_seq_checks(tmp_path):
    store = SQLiteStateStore(tmp_path / "state.db")

    assert store.relay_append_events(
        {
            "room": {"roomId": "missing"},
            "expectedControlSeq": 0,
            "targetId": "t1",
            "events": [{"eventId": "e1", "payload": {"x": 1}}],
        }
    ) == {"ok": False, "reason": "ROOM_NOT_FOUND"}

    store.relay_create_room(None, "room-ev")
    assert store.relay_append_events(
        {
            "room": {"roomId": "room-ev"},
            "expectedControlSeq": 1,
            "targetId": "t1",
            "events": [{"eventId": "e1", "payload": {"x": 1}}],
        }
    ) == {"ok": False, "reason": "INVALID_CONTROL_SEQ"}

    first = store.relay_append_events(
        {
            "room": {"roomId": "room-ev"},
            "expectedControlSeq": 0,
            "targetId": "t1",
            "events": [
                {"eventId": "e1", "payload": {"k": 1}},
                {"eventId": "e1", "payload": {"k": 1}},  # 同一バッチ内重複
                {"eventId": "e2", "payload": {"k": 2}},
            ],
        }
    )
    assert first == {
        "ok": True,
        "accepted": [
            {"eventId": "e1", "eventSeq": 1},
            {"eventId": "e1", "eventSeq": 1},
            {"eventId": "e2", "eventSeq": 2},
        ],
        "latestEventSeq": 2,
        "appended": True,
    }

    # 再送は重複排除され appended=False
    dup = store.relay_append_events(
        {
            "room": {"roomId": "room-ev"},
            "expectedControlSeq": 0,
            "targetId": "t1",
            "events": [{"eventId": "e2", "payload": {"k": 2}}],
        }
    )
    assert dup == {
        "ok": True,
        "accepted": [{"eventId": "e2", "eventSeq": 2}],
        "latestEventSeq": 2,
        "appended": False,
    }

    # 別 targetId の同 eventId は新規追記になる
    other_target = store.relay_append_events(
        {
            "room": {"roomId": "room-ev"},
            "expectedControlSeq": 0,
            "targetId": "t2",
            "events": [{"eventId": "e1", "payload": {"k": 3}}],
        }
    )
    assert other_target == {
        "ok": True,
        "accepted": [{"eventId": "e1", "eventSeq": 3}],
        "latestEventSeq": 3,
        "appended": True,
    }

    # controlSeq を進めた後は古い seq が STALE_CONTROL_SEQ になる
    store.relay_commit_control(
        {
            "room": {"roomId": "room-ev"},
            "expectedControlSeq": 0,
            "expectedHolderId": None,
            "expectedLeaseExpiresAt": None,
            "nextControlSeq": 1,
            "nextControl": {"sendFilter": {"mode": "ALL"}, "holderId": "op-1"},
            "nextLeaseExpiresAt": 5000,
            "now": 1000,
        }
    )
    stale = store.relay_append_events(
        {
            "room": {"roomId": "room-ev"},
            "expectedControlSeq": 0,
            "targetId": "t1",
            "events": [{"eventId": "e3", "payload": {"k": 4}}],
        }
    )
    assert stale == {"ok": False, "reason": "STALE_CONTROL_SEQ", "currentControlSeq": 1}


def test_relay_lease_expiry_queries(tmp_path):
    store = SQLiteStateStore(tmp_path / "state.db")
    assert store.relay_next_lease_expiry() is None
    assert store.relay_list_expired_lease_rooms(1000) == []

    store.relay_create_room(None, "r1")
    store.relay_create_room("t1", "r2")
    store.relay_commit_control(
        {
            "room": {"roomId": "r1"},
            "expectedControlSeq": 0,
            "expectedHolderId": None,
            "expectedLeaseExpiresAt": None,
            "nextControlSeq": 1,
            "nextControl": {"sendFilter": {"mode": "NONE"}, "holderId": "op-1"},
            "nextLeaseExpiresAt": 3000,
            "now": 1000,
        }
    )
    store.relay_commit_control(
        {
            "room": {"tenantId": "t1", "roomId": "r2"},
            "expectedControlSeq": 0,
            "expectedHolderId": None,
            "expectedLeaseExpiresAt": None,
            "nextControlSeq": 1,
            "nextControl": {"sendFilter": {"mode": "NONE"}, "holderId": "op-2"},
            "nextLeaseExpiresAt": 2000,
            "now": 1000,
        }
    )

    assert store.relay_next_lease_expiry() == 2000
    assert store.relay_list_expired_lease_rooms(1999) == []
    assert store.relay_list_expired_lease_rooms(2000) == [{"roomId": "r2", "tenantId": "t1"}]
    expired_both = store.relay_list_expired_lease_rooms(3000)
    assert {"roomId": "r1"} in expired_both
    assert {"roomId": "r2", "tenantId": "t1"} in expired_both
