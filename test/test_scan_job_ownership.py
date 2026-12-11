"""スキャンのジョブの持ち主（ADR-004 2.6、#117 D-5）: SQLiteStateStore のジョブのメソッドのテスト。

時間は固定の時刻（``FakeClock``）を注入して確かめる。実時間の sleep には頼らない。
"""

from datetime import datetime, timedelta, timezone
import sqlite3

import pytest

from storage import JobLostError, JobNotOwnedError, ScanAlreadyRunningError, SQLiteStateStore, sqlite_store

T0 = datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)


class FakeClock:
    """進めた分だけ時刻が動く、固定の現在時刻。"""

    def __init__(self, start: datetime = T0) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def store(tmp_path, clock) -> SQLiteStateStore:
    return SQLiteStateStore(tmp_path / "state.db", clock=clock)


def _rows(store: SQLiteStateStore, sql: str, params: tuple = ()) -> list[tuple]:
    conn = sqlite3.connect(str(store.db_path))
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def _insert_active(store: SQLiteStateStore, job_id: str, profile: str, started_at: str, heartbeat_at=None) -> None:
    """時間切れの処理を通さずに、直接 INSERT する（部分一意インデックスだけが守る）。"""
    conn = sqlite3.connect(str(store.db_path))
    try:
        conn.execute(
            "INSERT INTO scan_jobs (id, profile, status, trigger_source, started_at, heartbeat_at) "
            "VALUES (?, ?, 'running', 'web', ?, ?)",
            (job_id, profile, started_at, heartbeat_at),
        )
        conn.commit()
    finally:
        conn.close()


# ----------------------------------------------------------------------
# try_create_running_job / 時間切れの引き継ぎ
# ----------------------------------------------------------------------


def test_try_create_running_job_records_heartbeat_and_trigger_source(store, clock):
    job = store.try_create_running_job("jav", trigger_source="cli")

    assert job["status"] == "running"
    assert job["trigger_source"] == "cli"
    assert job["heartbeat_at"] == job["started_at"] == "2026-01-01T00:00:00.000000Z"


def test_try_create_running_job_takes_over_a_stale_job(store, clock):
    stale = store.try_create_running_job("jav")
    clock.advance(sqlite_store.JOB_TTL_SECONDS + 1)

    fresh = store.try_create_running_job("jav", trigger_source="cli")

    assert fresh["id"] != stale["id"]
    failed = store.get_job(stale["id"])
    assert failed is not None
    assert failed["status"] == "failed"
    assert "timed out" in failed["error_message"]
    assert failed["finished_at"] != ""


def test_try_create_running_job_rejects_a_job_that_is_not_stale(store, clock):
    job = store.try_create_running_job("jav")
    clock.advance(sqlite_store.JOB_TTL_SECONDS - 1)

    with pytest.raises(ScanAlreadyRunningError) as excinfo:
        store.try_create_running_job("jav", trigger_source="cli")

    assert excinfo.value.job_id == job["id"]
    assert store.get_job(job["id"])["status"] == "running"


def test_try_create_running_job_uses_the_latest_heartbeat_not_started_at(store, clock):
    job = store.try_create_running_job("jav")
    clock.advance(sqlite_store.JOB_TTL_SECONDS - 10)
    assert store.touch_job(job["id"]) is True
    clock.advance(sqlite_store.JOB_TTL_SECONDS - 10)  # 開始からは TTL を超えたが、最後の更新からは超えない

    with pytest.raises(ScanAlreadyRunningError):
        store.try_create_running_job("jav")


def test_try_create_running_job_only_takes_over_the_same_profile(store, clock):
    other = store.try_create_running_job("other")
    clock.advance(sqlite_store.JOB_TTL_SECONDS + 1)

    store.try_create_running_job("jav")

    assert store.get_job(other["id"])["status"] == "running"


def test_stale_threshold_can_be_replaced_through_the_module_constant(store, clock, monkeypatch):
    job = store.try_create_running_job("jav")
    monkeypatch.setattr(sqlite_store, "JOB_TTL_SECONDS", 5.0)
    clock.advance(6)

    fresh = store.try_create_running_job("jav")

    assert fresh["id"] != job["id"]


def test_started_job_without_heartbeat_uses_started_at(store, clock):
    """前の版（版 3）が作った heartbeat_at が NULL のジョブは、started_at で時間切れを判定する。"""
    _insert_active(store, "legacy", "jav", "2025-12-31T23:00:00Z")

    fresh = store.try_create_running_job("jav")

    assert store.get_job("legacy")["status"] == "failed"
    assert fresh["status"] == "running"


def test_partial_unique_index_rejects_a_second_active_job_without_the_stale_logic(store):
    store.try_create_running_job("jav")

    with pytest.raises(sqlite3.IntegrityError):
        _insert_active(store, "direct", "jav", "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z")

    # 別プロファイルと、終了したジョブは妨げない
    _insert_active(store, "other-job", "other", "2026-01-01T00:00:00Z")
    conn = sqlite3.connect(str(store.db_path))
    try:
        conn.execute(
            "INSERT INTO scan_jobs (id, profile, status, trigger_source, started_at) "
            "VALUES ('done-1', 'jav', 'failed', 'web', '2026-01-01T00:00:00Z')"
        )
        conn.commit()
    finally:
        conn.close()


# ----------------------------------------------------------------------
# adopt_job
# ----------------------------------------------------------------------


def test_adopt_job_updates_heartbeat_of_a_running_job(store, clock):
    job = store.try_create_running_job("jav", trigger_source="web")
    clock.advance(20)

    adopted = store.adopt_job(job["id"], "jav")

    assert adopted["id"] == job["id"]
    assert adopted["heartbeat_at"] == "2026-01-01T00:00:20.000000Z"
    assert adopted["started_at"] == job["started_at"]


def test_adopt_job_rejects_another_profile(store):
    job = store.try_create_running_job("jav")

    with pytest.raises(JobNotOwnedError) as excinfo:
        store.adopt_job(job["id"], "other")

    assert excinfo.value.job_id == job["id"]
    assert "another profile" in excinfo.value.reason


def test_adopt_job_rejects_a_missing_job(store):
    with pytest.raises(JobNotOwnedError) as excinfo:
        store.adopt_job("no-such-job", "jav")

    assert "does not exist" in excinfo.value.reason


def test_adopt_job_rejects_a_finished_job_and_does_not_touch_it(store, clock):
    job = store.try_create_running_job("jav")
    store.finish_job(job["id"], "failed", error_message="x")
    clock.advance(10)

    with pytest.raises(JobNotOwnedError):
        store.adopt_job(job["id"], "jav")

    assert store.get_job(job["id"])["heartbeat_at"] == job["heartbeat_at"]


# ----------------------------------------------------------------------
# touch_job / is_job_running
# ----------------------------------------------------------------------


def test_touch_job_returns_true_while_running_and_false_after_finish(store, clock):
    job = store.try_create_running_job("jav")
    clock.advance(30)

    assert store.touch_job(job["id"]) is True
    assert store.get_job(job["id"])["heartbeat_at"] == "2026-01-01T00:00:30.000000Z"
    assert store.is_job_running(job["id"]) is True

    store.finish_job(job["id"], "succeeded", exit_code=0)

    assert store.touch_job(job["id"]) is False
    assert store.is_job_running(job["id"]) is False


def test_touch_job_returns_false_for_a_missing_job(store):
    assert store.touch_job("no-such-job") is False
    assert store.is_job_running("no-such-job") is False


# ----------------------------------------------------------------------
# fail_stale_jobs
# ----------------------------------------------------------------------


def test_fail_stale_jobs_fails_only_old_jobs_across_profiles(store, clock):
    old_a = store.try_create_running_job("a")
    old_b = store.try_create_running_job("b")
    clock.advance(100)
    young = store.try_create_running_job("c")
    clock.advance(100)  # old_a / old_b は 200 秒前、young は 100 秒前
    done = store.try_create_running_job("d")
    store.finish_job(done["id"], "succeeded", exit_code=0)

    count = store.fail_stale_jobs(180, "stale for test")

    assert count == 2
    assert store.get_job(old_a["id"])["status"] == "failed"
    assert store.get_job(old_a["id"])["error_message"] == "stale for test"
    assert store.get_job(old_b["id"])["status"] == "failed"
    assert store.get_job(young["id"])["status"] == "running"
    assert store.get_job(done["id"])["status"] == "succeeded"
    assert store.fail_stale_jobs(180, "again") == 0


def test_fail_stale_jobs_uses_the_default_ttl_constant(store, clock):
    job = store.try_create_running_job("jav")
    clock.advance(sqlite_store.JOB_TTL_SECONDS + 1)

    assert store.fail_stale_jobs() == 1
    assert store.get_job(job["id"])["status"] == "failed"


def test_fail_stale_jobs_skips_a_job_updated_just_before(store, clock):
    """時間切れの判定と更新は同じ UPDATE の WHERE で行うため、直前に更新されたジョブは対象外になる。"""
    job = store.try_create_running_job("jav")
    clock.advance(200)
    assert store.touch_job(job["id"]) is True  # 時間切れの判定の直前に、持ち主が更新した

    assert store.fail_stale_jobs(180, "stale") == 0
    assert store.get_job(job["id"])["status"] == "running"


def test_fail_stale_jobs_does_not_touch_a_job_finished_in_between(store, clock):
    job = store.try_create_running_job("jav")
    store.finish_job(job["id"], "succeeded", exit_code=0)
    clock.advance(1000)

    assert store.fail_stale_jobs(180, "stale") == 0
    assert store.get_job(job["id"])["status"] == "succeeded"


# ----------------------------------------------------------------------
# finish_job / finish_job_if_running / cancel_job
# ----------------------------------------------------------------------


def test_finish_job_does_not_overwrite_a_finished_job(store):
    job = store.try_create_running_job("jav")
    assert store.cancel_job(job["id"], "cancelled by test") is True

    result = store.finish_job(job["id"], "succeeded", exit_code=0, summary={"url_count": 3})

    assert result is not None
    assert result["status"] == "cancelled"
    assert result["error_message"] == "cancelled by test"
    assert result["exit_code"] is None
    assert result["summary"] == {}


def test_finish_job_if_running_tells_whether_it_updated(store):
    job = store.try_create_running_job("jav")

    assert store.finish_job_if_running(job["id"], "succeeded", exit_code=0, summary={"url_count": 2}) is True
    assert store.finish_job_if_running(job["id"], "failed", error_message="late") is False

    final = store.get_job(job["id"])
    assert final["status"] == "succeeded"
    assert final["summary"] == {"url_count": 2}
    assert final["error_message"] == ""


def test_finish_job_if_running_does_not_overwrite_a_stale_failed_job(store, clock):
    job = store.try_create_running_job("jav")
    clock.advance(sqlite_store.JOB_TTL_SECONDS + 1)
    store.fail_stale_jobs()

    assert store.finish_job_if_running(job["id"], "succeeded", exit_code=0) is False
    assert store.get_job(job["id"])["status"] == "failed"


def test_finish_job_returns_none_for_a_missing_job_and_rejects_bad_status(store):
    assert store.finish_job("no-such-job", "failed") is None
    assert store.finish_job_if_running("no-such-job", "failed") is False
    job = store.try_create_running_job("jav")
    with pytest.raises(ValueError):
        store.finish_job(job["id"], "running")
    # cancelled は cancel_job だけが付ける。終了の API からは付けられない
    with pytest.raises(ValueError):
        store.finish_job(job["id"], "cancelled")
    assert store.get_job(job["id"])["status"] == "running"


def test_cancel_job_succeeds_once_then_reports_already_finished(store):
    job = store.try_create_running_job("jav")

    assert store.cancel_job(job["id"], "cancelled by operator") is True
    cancelled = store.get_job(job["id"])
    assert cancelled["status"] == "cancelled"  # 失敗（failed）とは区別する
    assert cancelled["error_message"] == "cancelled by operator"
    assert cancelled["finished_at"] != ""

    assert store.cancel_job(job["id"], "again") is False
    assert store.get_job(job["id"])["error_message"] == "cancelled by operator"
    # 取り消したあとは、同じプロファイルで新しいジョブを作れる
    assert store.try_create_running_job("jav")["status"] == "running"


def test_cancelled_job_is_finished_and_is_never_overwritten_by_stale_handling(store, clock):
    job = store.try_create_running_job("jav")
    assert store.cancel_job(job["id"]) is True

    # 取り消したジョブは、終了済みの履歴として一覧に残り、状態は cancelled のまま
    assert [j["status"] for j in store.list_jobs(profile="jav")] == ["cancelled"]
    assert store.is_job_running(job["id"]) is False

    # 時間切れの処理は、未終了のジョブだけを failed にする。cancelled は上書きしない
    clock.advance(sqlite_store.JOB_TTL_SECONDS + 1)
    assert store.fail_stale_jobs() == 0
    assert store.get_job(job["id"])["status"] == "cancelled"

    # 取り消しは、その後の取り消しや終了でも変わらない
    assert store.cancel_job(job["id"]) is False
    assert store.finish_job_if_running(job["id"], "failed", error_message="late") is False
    assert store.get_job(job["id"])["status"] == "cancelled"


def test_cancel_job_for_a_succeeded_or_missing_job_returns_false(store):
    job = store.try_create_running_job("jav")
    store.finish_job(job["id"], "succeeded", exit_code=0)

    assert store.cancel_job(job["id"]) is False
    assert store.get_job(job["id"])["status"] == "succeeded"
    assert store.cancel_job("no-such-job") is False


# ----------------------------------------------------------------------
# スキャン結果の保存が job_id を確かめる
# ----------------------------------------------------------------------


def _add_url(store: SQLiteStateStore) -> dict:
    return store.add_url("jav", "https://example.com/a")


def test_update_scan_results_writes_while_the_job_is_running(store):
    row = _add_url(store)
    job = store.try_create_running_job("jav")

    changed = store.update_scan_results("jav", [{"id": row["id"], "result_vl": "h1"}], job_id=job["id"])

    assert changed == 1
    assert store.list_urls("jav")[0]["result_vl"] == "h1"


def test_update_scan_results_writes_nothing_and_raises_when_the_job_is_not_running(store):
    row = _add_url(store)
    job = store.try_create_running_job("jav")
    store.cancel_job(job["id"], "cancelled")

    with pytest.raises(JobLostError) as excinfo:
        store.update_scan_results("jav", [{"id": row["id"], "result_vl": "h1"}], job_id=job["id"])

    assert excinfo.value.job_id == job["id"]
    assert store.list_urls("jav")[0]["result_vl"] == ""


def test_update_scan_results_raises_for_a_missing_job(store):
    row = _add_url(store)

    with pytest.raises(JobLostError):
        store.update_scan_results("jav", [{"id": row["id"], "result_vl": "h1"}], job_id="no-such-job")

    assert store.list_urls("jav")[0]["result_vl"] == ""


def test_update_scan_results_raises_even_with_empty_updates_when_the_job_is_lost(store):
    job = store.try_create_running_job("jav")
    store.finish_job(job["id"], "failed", error_message="x")

    with pytest.raises(JobLostError):
        store.update_scan_results("jav", [], job_id=job["id"])


def test_update_scan_results_without_job_id_behaves_as_before(store):
    row = _add_url(store)

    assert store.update_scan_results("jav", [{"id": row["id"], "result_vl": "h2"}]) == 1
    assert store.update_scan_results("jav", []) == 0
    assert store.list_urls("jav")[0]["result_vl"] == "h2"
