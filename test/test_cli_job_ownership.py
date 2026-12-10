"""スキャンの CLI（web-cheackerV3.py）がジョブを持つ（ADR-004 2.6、#117 D-5）ことのテスト。

登録・引き継ぎ・生きていることを示す時刻の更新・ジョブを失ったときの動き・終了・終了コード 82/83 を確かめる。
ブラウザとメール送信は偽の仕組みに差し替える。
"""

import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest
from test_web_cheacker import _load_web_checker_module, _mock_playwright
import yaml

from storage import JobLostError, JobNotOwnedError, ScanAlreadyRunningError, SQLiteStateStore, sqlite_store
from storage.exit_codes import EXIT_JOB_LOST, EXIT_SCAN_ALREADY_RUNNING

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def mod():
    return _load_web_checker_module()


def _setup(tmp_path: Path, monkeypatch) -> SQLiteStateStore:
    """`main()` が使う作業ディレクトリ（メール通知あり・URL が1件）を作り、その DB のストアを返す。"""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["web-cheackerV3.py", "jav"])
    monkeypatch.delenv("WCM_DB_PATH", raising=False)
    monkeypatch.delenv("WCM_JOB_ID", raising=False)
    user_dir = tmp_path / "users" / "jav"
    user_dir.mkdir(parents=True)
    (user_dir / "mail.yaml").write_text(
        yaml.safe_dump({"gmail": {"receiver_mail": "to@example.com", "account": "from@example.com", "password": "pw"}}),
        encoding="utf-8",
    )
    (user_dir / "config.yaml").write_text(
        yaml.safe_dump(
            {
                "notification": {"type": "email", "notify_on_error": True},
                "scan": {"worker_threads": 1},
                "screenshot": {"enabled": False},
            }
        ),
        encoding="utf-8",
    )
    (user_dir / "cheacker_url.json").write_text(
        json.dumps([{"url": "https://example.com/page", "result_vl": "old_hash"}]), encoding="utf-8"
    )
    return SQLiteStateStore(tmp_path / "data" / "web_cheacker.db")


class _Env:
    """テストの共通の準備: 偽のブラウザ・偽のメール送信・強制終了の記録。"""

    def __init__(self, tmp_path: Path, monkeypatch, mod) -> None:
        self.store = _setup(tmp_path, monkeypatch)
        self.mod = mod
        self.mails: list[dict] = []
        self.forced_exits: list[int] = []
        _mock_playwright(monkeypatch, mod)
        monkeypatch.setattr(mod, "send_email", lambda *a, **k: self.mails.append(k))
        monkeypatch.setattr(mod, "_force_exit", self.forced_exits.append)

    def patch_process_url(self, monkeypatch, fake) -> None:
        monkeypatch.setattr(self.mod, "process_url_async", fake)

    def only_job(self) -> dict:
        jobs = self.store.list_jobs("jav")
        assert len(jobs) == 1
        return jobs[0]

    def url_hash(self) -> str:
        return self.store.list_urls("jav")[0]["result_vl"]


@pytest.fixture
def env(tmp_path, monkeypatch, mod) -> _Env:
    return _Env(tmp_path, monkeypatch, mod)


async def _changed_hash(url, index_num, data_manager, error_list, config, semaphore, browser):
    data_manager.df.at[index_num, "result_vl"] = "new_hash"


# ----------------------------------------------------------------------
# 登録・引き継ぎ・終了
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_direct_run_registers_a_cli_job_and_finishes_it_as_succeeded(env, monkeypatch):
    seen_while_running: list[dict] = []

    async def fake_process_url(url, index_num, data_manager, error_list, config, semaphore, browser):
        seen_while_running.append(env.only_job())
        await _changed_hash(url, index_num, data_manager, error_list, config, semaphore, browser)

    env.patch_process_url(monkeypatch, fake_process_url)

    await env.mod.main()

    assert seen_while_running[0]["status"] == "running"
    assert seen_while_running[0]["trigger_source"] == "cli"
    job = env.only_job()
    assert job["status"] == "succeeded"
    assert job["exit_code"] == 0
    assert job["summary"] == {"url_count": 1}
    assert job["finished_at"] != ""
    assert job["heartbeat_at"] is not None
    assert env.url_hash() == "new_hash"
    assert len(env.mails) == 1


@pytest.mark.asyncio
async def test_job_id_from_the_environment_is_adopted_instead_of_creating_a_new_job(env, monkeypatch):
    web_job = env.store.try_create_running_job("jav", trigger_source="web")
    monkeypatch.setenv("WCM_JOB_ID", web_job["id"])
    env.patch_process_url(monkeypatch, _changed_hash)

    await env.mod.main()

    job = env.only_job()
    assert job["id"] == web_job["id"]
    assert job["trigger_source"] == "web"
    assert job["status"] == "succeeded"
    assert job["summary"] == {"url_count": 1}


@pytest.mark.asyncio
async def test_job_id_that_cannot_be_adopted_stops_with_exit_code_83_before_scanning(env, monkeypatch):
    other = env.store.try_create_running_job("other", trigger_source="web")
    ran: list[str] = []

    async def fake_process_url(*args, **kwargs):
        ran.append("scanned")

    env.patch_process_url(monkeypatch, fake_process_url)

    for bad_id in ("no-such-job", other["id"]):  # 存在しない、別のプロファイルのジョブ
        monkeypatch.setenv("WCM_JOB_ID", bad_id)
        with pytest.raises(JobNotOwnedError) as excinfo:
            await env.mod.main()
        assert excinfo.value.exit_code == EXIT_JOB_LOST == 83

    assert ran == [] and env.mails == []
    assert env.store.get_job(other["id"])["status"] == "running"
    assert env.store.list_jobs("jav") == []


@pytest.mark.asyncio
async def test_already_running_job_stops_with_exit_code_82_and_names_the_running_job(env, monkeypatch):
    running = env.store.try_create_running_job("jav", trigger_source="web")
    ran: list[str] = []

    async def fake_process_url(*args, **kwargs):
        ran.append("scanned")

    env.patch_process_url(monkeypatch, fake_process_url)

    with pytest.raises(ScanAlreadyRunningError) as excinfo:
        await env.mod.main()

    assert excinfo.value.exit_code == EXIT_SCAN_ALREADY_RUNNING == 82
    assert excinfo.value.job_id == running["id"]
    assert ran == [] and env.mails == []
    assert env.only_job()["status"] == "running"


@pytest.mark.asyncio
async def test_stale_job_of_the_same_profile_is_taken_over_by_a_direct_run(env, monkeypatch):
    stale = env.store.try_create_running_job("jav", trigger_source="web")
    with env.store._connect() as conn:
        conn.execute(
            "UPDATE scan_jobs SET started_at = ?, heartbeat_at = ? WHERE id = ?",
            ("2000-01-01T00:00:00Z",) * 2 + (stale["id"],),
        )
    env.patch_process_url(monkeypatch, _changed_hash)

    await env.mod.main()

    assert env.store.get_job(stale["id"])["status"] == "failed"
    jobs = env.store.list_jobs("jav")
    assert sorted(j["status"] for j in jobs) == ["failed", "succeeded"]


@pytest.mark.asyncio
async def test_failure_marks_the_job_failed_with_a_reason_and_keeps_the_exception(env, monkeypatch):
    async def exploding_process_url(*args, **kwargs):
        raise RuntimeError("scan blew up")

    env.patch_process_url(monkeypatch, exploding_process_url)

    with pytest.raises(RuntimeError, match="scan blew up"):
        await env.mod.main()

    job = env.only_job()
    assert job["status"] == "failed"
    assert job["exit_code"] == 1
    assert job["error_message"] == "Scan failed (RuntimeError)."


@pytest.mark.asyncio
async def test_keyboard_interrupt_marks_the_job_failed_as_interrupted(env, monkeypatch):
    async def interrupted_scan(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(env.mod, "_scan", interrupted_scan)

    with pytest.raises(KeyboardInterrupt):
        await env.mod.main()

    job = env.only_job()
    assert job["status"] == "failed"
    assert job["error_message"] == "Scan interrupted."


@pytest.mark.asyncio
async def test_cancellation_marks_the_job_failed_as_interrupted(env, monkeypatch):
    started = asyncio.Event()

    async def waiting_scan(*args, **kwargs):
        started.set()
        await asyncio.sleep(60)

    monkeypatch.setattr(env.mod, "_scan", waiting_scan)
    task = asyncio.create_task(env.mod.main())
    await started.wait()

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    job = env.only_job()
    assert job["status"] == "failed"
    assert job["error_message"] == "Scan interrupted."


@pytest.mark.asyncio
async def test_finishing_does_not_overwrite_a_job_that_was_already_failed(env, monkeypatch):
    """CLI が終わる前にサーバーが failed にしていても、エラーにせず、記録を上書きしない。"""

    async def fake_process_url(url, index_num, data_manager, error_list, config, semaphore, browser):
        pass  # 変更なし。保存もメールもない

    env.patch_process_url(monkeypatch, fake_process_url)
    original_scan = env.mod._scan

    async def scan_then_fail_job(store, profile, job_id, *args, **kwargs):
        await original_scan(store, profile, job_id, *args, **kwargs)
        store.fail_stale_jobs(-1, "failed by the server while finishing")

    monkeypatch.setattr(env.mod, "_scan", scan_then_fail_job)

    await env.mod.main()  # 例外にならない

    job = env.only_job()
    assert job["status"] == "failed"
    assert job["error_message"] == "failed by the server while finishing"


# ----------------------------------------------------------------------
# 生きていることを示す時刻の更新（別のスレッド）
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_heartbeat_thread_touches_the_job_periodically_off_the_event_loop(env, monkeypatch):
    monkeypatch.setattr(sqlite_store, "JOB_HEARTBEAT_INTERVAL_SECONDS", 0.01)
    touch_threads: list[str] = []
    original_touch = SQLiteStateStore.touch_job

    def spy_touch(self, job_id):
        touch_threads.append(threading.current_thread().name)
        return original_touch(self, job_id)

    monkeypatch.setattr(SQLiteStateStore, "touch_job", spy_touch)

    async def slow_process_url(url, index_num, data_manager, error_list, config, semaphore, browser):
        deadline = time.monotonic() + 5
        while len(touch_threads) < 3 and time.monotonic() < deadline:
            await asyncio.sleep(0.01)

    env.patch_process_url(monkeypatch, slow_process_url)

    await env.mod.main()

    assert len(touch_threads) >= 3
    assert all(name.startswith("job-heartbeat-") for name in touch_threads)
    assert threading.current_thread().name not in touch_threads
    assert env.only_job()["status"] == "succeeded"


def test_heartbeat_keeps_running_when_touch_raises_temporarily(mod):
    class FlakyStore:
        def __init__(self) -> None:
            self.calls = 0

        def touch_job(self, job_id):
            self.calls += 1
            if self.calls == 1:
                raise OSError("database is busy")
            return True

    cancelled: list[object] = []
    loop = SimpleNamespace(call_soon_threadsafe=lambda cb, *a: cancelled.append(cb))
    store = FlakyStore()
    heartbeat = mod.JobHeartbeat(store, "job-1", loop, SimpleNamespace(cancel=lambda: None), interval=0.01, grace=0.01)

    heartbeat.start()
    deadline = time.monotonic() + 5
    while store.calls < 3 and time.monotonic() < deadline:
        time.sleep(0.01)
    heartbeat.stop()

    assert store.calls >= 3
    assert heartbeat.lost is False and cancelled == []


def test_heartbeat_forces_exit_83_when_the_scan_does_not_stop_after_the_job_is_lost(mod, monkeypatch):
    forced: list[int] = []
    monkeypatch.setattr(mod, "_force_exit", forced.append)
    cancelled: list[object] = []
    task = SimpleNamespace(cancel=lambda: None)
    loop = SimpleNamespace(call_soon_threadsafe=lambda cb, *a: cancelled.append(cb))
    store = SimpleNamespace(touch_job=lambda job_id: False)
    heartbeat = mod.JobHeartbeat(store, "job-1", loop, task, interval=0.01, grace=0.05)

    heartbeat.start()
    deadline = time.monotonic() + 5
    while not forced and time.monotonic() < deadline:
        time.sleep(0.01)
    heartbeat.stop()

    assert heartbeat.lost is True
    assert cancelled == [task.cancel]  # メインのタスクの取り消しを、イベントループへ依頼した
    assert forced == [83]


def test_heartbeat_does_not_force_exit_when_the_scan_stops_within_the_grace_period(mod, monkeypatch):
    forced: list[int] = []
    monkeypatch.setattr(mod, "_force_exit", forced.append)
    loop = SimpleNamespace(call_soon_threadsafe=lambda cb, *a: None)
    store = SimpleNamespace(touch_job=lambda job_id: False)
    heartbeat = mod.JobHeartbeat(store, "job-1", loop, SimpleNamespace(cancel=lambda: None), interval=0.01, grace=5.0)

    heartbeat.start()
    deadline = time.monotonic() + 5
    while not heartbeat.lost and time.monotonic() < deadline:
        time.sleep(0.01)
    heartbeat.stop()  # プロセスが終わる（スレッドが止められる）

    assert heartbeat.lost is True
    assert forced == []


# ----------------------------------------------------------------------
# ジョブを失ったとき（保存せず、メールを送らず、83 で終わる）
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cancelled_job_stops_the_scan_without_saving_or_mailing(env, monkeypatch):
    monkeypatch.setattr(sqlite_store, "JOB_HEARTBEAT_INTERVAL_SECONDS", 0.01)
    save_calls: list[int] = []
    original_save = env.mod.DataManager.save_data
    monkeypatch.setattr(env.mod.DataManager, "save_data", lambda self: (save_calls.append(1), original_save(self))[1])

    async def cancelled_during_scan(url, index_num, data_manager, error_list, config, semaphore, browser):
        data_manager.df.at[index_num, "result_vl"] = "new_hash"
        assert env.store.cancel_job(env.only_job()["id"], "cancelled by operator") is True
        # 次の時刻の更新で、CLI が気づいてメインのタスクを取り消す
        await asyncio.sleep(30)

    env.patch_process_url(monkeypatch, cancelled_during_scan)

    started = time.monotonic()
    with pytest.raises(JobLostError) as excinfo:
        await env.mod.main()

    assert time.monotonic() - started < 20
    assert excinfo.value.exit_code == EXIT_JOB_LOST == 83
    assert save_calls == []
    assert env.url_hash() == "old_hash"
    assert env.mails == []
    assert env.forced_exits == []
    job = env.only_job()
    assert job["status"] == "cancelled"  # CLI の終了処理（failed）で上書きしない
    assert job["error_message"] == "cancelled by operator"


@pytest.mark.asyncio
async def test_save_raises_job_lost_and_writes_nothing_when_the_job_was_cancelled_before_saving(env, monkeypatch):
    async def cancelled_then_changed(url, index_num, data_manager, error_list, config, semaphore, browser):
        data_manager.df.at[index_num, "result_vl"] = "new_hash"
        env.store.cancel_job(env.only_job()["id"], "cancelled by operator")

    env.patch_process_url(monkeypatch, cancelled_then_changed)

    with pytest.raises(JobLostError):
        await env.mod.main()

    assert env.url_hash() == "old_hash"
    assert env.mails == []
    assert env.only_job()["error_message"] == "cancelled by operator"


@pytest.mark.asyncio
async def test_mail_is_not_sent_when_the_job_is_no_longer_running_just_before_sending(env, monkeypatch):
    original_save = env.mod.DataManager.save_data
    saves: list[int] = []

    def save_then_cancel_job(self):
        original_save(self)
        saves.append(1)
        if len(saves) == 2:  # 2回目の保存（通知の直前）のあとに、取り消される
            env.store.cancel_job(env.only_job()["id"], "cancelled before mail")

    monkeypatch.setattr(env.mod.DataManager, "save_data", save_then_cancel_job)
    env.patch_process_url(monkeypatch, _changed_hash)

    with pytest.raises(JobLostError):
        await env.mod.main()

    assert env.url_hash() == "new_hash"  # 取り消される前に保存した結果は残る
    assert env.mails == []
    assert env.only_job()["error_message"] == "cancelled before mail"


@pytest.mark.asyncio
async def test_error_mail_is_not_sent_when_the_job_is_lost_after_the_update_mail(env, monkeypatch):
    async def failing_url(url, index_num, data_manager, error_list, config, semaphore, browser):
        error_list.append([url, "Empty result page detected"])

    async def update_notification_then_cancel(self, diff_urls, image_list):
        env.store.cancel_job(env.only_job()["id"], "cancelled between mails")

    monkeypatch.setattr(env.mod.NotificationManager, "send_update_notification", update_notification_then_cancel)
    env.patch_process_url(monkeypatch, failing_url)

    with pytest.raises(JobLostError):
        await env.mod.main()

    assert env.mails == []


# ----------------------------------------------------------------------
# 実際に CLI のプロセスを起動して、終了コードを確かめる（ブラウザの前に止まる場合だけ）
# ----------------------------------------------------------------------


def _run_cli(tmp_path: Path, extra_env: dict[str, str]) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k not in ("WCM_JOB_ID", "WCM_DB_PATH")}
    env.update(
        {
            "PYTHONPATH": str(ROOT / "src"),
            "WCM_DB_PATH": str(tmp_path / "data" / "web_cheacker.db"),
            "PYTHONIOENCODING": "utf-8",
            **extra_env,
        }
    )
    return subprocess.run(
        [sys.executable, str(ROOT / "src" / "web-cheackerV3.py"), "jav"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )


def test_cli_process_exits_with_82_when_a_scan_is_already_running(tmp_path):
    store = SQLiteStateStore(tmp_path / "data" / "web_cheacker.db")
    running = store.try_create_running_job("jav", trigger_source="web")

    proc = _run_cli(tmp_path, {})

    assert proc.returncode == 82, proc.stderr
    assert "すでに実行中" in proc.stderr and running["id"] in proc.stderr
    assert store.get_job(running["id"])["status"] == "running"


def test_cli_process_exits_with_83_when_the_job_id_cannot_be_adopted(tmp_path):
    store = SQLiteStateStore(tmp_path / "data" / "web_cheacker.db")

    proc = _run_cli(tmp_path, {"WCM_JOB_ID": "no-such-job"})

    assert proc.returncode == 83, proc.stderr
    assert "引き継げませんでした" in proc.stderr and "no-such-job" in proc.stderr
    assert store.list_jobs("jav") == []
