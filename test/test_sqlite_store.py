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
