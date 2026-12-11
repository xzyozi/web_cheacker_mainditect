"""正本サーバーのスキャンのジョブの扱い（ADR-004 2.6、#117 D-5）のテスト。

ジョブの持ち主はスキャンの CLI で、サーバーは終わったあとに未終了のジョブだけを条件付きで failed にする。
"""

import asyncio
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

from aiohttp.test_utils import TestClient, TestServer
import pytest
from test_web_api_server import _setup_workspace

from storage import SQLiteStateStore
from web_api import AuthConfig, create_app, server

HEADERS = {"Authorization": "Bearer tok-jobs"}
AUTH = AuthConfig(static_token="tok-jobs")


async def _wait_for_status(client: TestClient, job_id: str, expected: set[str], tries: int = 100) -> dict:
    current: dict = {}
    for _ in range(tries):
        current = (await (await client.get(f"/api/scans/{job_id}", headers=HEADERS)).json())["job"]
        if current["status"] in expected:
            return current
        await asyncio.sleep(0.02)
    raise AssertionError(f"job did not reach {expected}: {current}")


def _db(base: Path) -> Path:
    return base / "data" / "web_cheacker.db"


async def _start(client: TestClient) -> dict:
    res = await client.post("/api/profiles/jav/scans", headers=HEADERS)
    assert res.status == 202
    return (await res.json())["job"]


# ----------------------------------------------------------------------
# runner に job_id が渡る / サーバーは CLI が終えたジョブを上書きしない
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_runner_receives_the_profile_and_the_registered_job_id(tmp_path):
    base = _setup_workspace(tmp_path)
    calls: list[tuple[str, str, str]] = []
    store = SQLiteStateStore(_db(base))

    async def runner(profile: str, job_id: str) -> int:
        calls.append((profile, job_id, store.get_job(job_id)["status"]))
        store.adopt_job(job_id, profile)
        store.finish_job_if_running(job_id, "succeeded", exit_code=0, summary={"url_count": 1})
        return 0

    app = create_app(base_dir=base, db_path=_db(base), auth_config=AUTH, scan_runner=runner)
    async with TestClient(TestServer(app)) as client:
        job = await _start(client)
        await _wait_for_status(client, job["id"], {"succeeded"})

    assert calls == [("jav", job["id"], "running")]


@pytest.mark.asyncio
async def test_server_does_not_overwrite_a_job_finished_by_the_cli(tmp_path):
    base = _setup_workspace(tmp_path)
    store = SQLiteStateStore(_db(base))

    async def runner(profile: str, job_id: str) -> int:
        store.finish_job_if_running(
            job_id, "succeeded", exit_code=0, summary={"url_count": 99, "note": "written by the cli"}
        )
        return 0

    app = create_app(base_dir=base, db_path=_db(base), auth_config=AUTH, scan_runner=runner)
    async with TestClient(TestServer(app)) as client:
        job = await _start(client)
        await asyncio.sleep(0.2)  # サーバーが runner のあとの処理を終えるのを待つ
        current = await _wait_for_status(client, job["id"], {"succeeded"})

    # サーバーはもう件数を数えない。CLI の記録のまま残る
    assert current["summary"] == {"url_count": 99, "note": "written by the cli"}
    assert current["exit_code"] == 0 and current["error_message"] == ""


@pytest.mark.asyncio
async def test_server_keeps_the_failure_reason_written_by_the_cli(tmp_path):
    base = _setup_workspace(tmp_path)
    store = SQLiteStateStore(_db(base))

    async def runner(profile: str, job_id: str) -> int:
        store.finish_job_if_running(job_id, "failed", exit_code=1, error_message="Scan failed (RuntimeError).")
        return 1

    app = create_app(base_dir=base, db_path=_db(base), auth_config=AUTH, scan_runner=runner)
    async with TestClient(TestServer(app)) as client:
        job = await _start(client)
        await asyncio.sleep(0.2)
        current = await _wait_for_status(client, job["id"], {"failed"})

    assert current["error_message"] == "Scan failed (RuntimeError)."
    assert current["exit_code"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("returned", "message"),
    [(0, "Scan process exited without finishing the job."), (3, "Scan process exited with code 3.")],
)
async def test_server_fails_a_job_the_cli_could_not_finish(tmp_path, returned, message):
    base = _setup_workspace(tmp_path)

    async def runner(profile: str, job_id: str) -> int:
        return returned

    app = create_app(base_dir=base, db_path=_db(base), auth_config=AUTH, scan_runner=runner)
    async with TestClient(TestServer(app)) as client:
        job = await _start(client)
        current = await _wait_for_status(client, job["id"], {"failed"})

    assert current["error_message"] == message
    assert current["exit_code"] == returned


@pytest.mark.asyncio
async def test_server_fails_the_job_when_the_runner_raises(tmp_path):
    base = _setup_workspace(tmp_path)

    async def runner(profile: str, job_id: str) -> int:
        raise RuntimeError("cannot spawn")

    app = create_app(base_dir=base, db_path=_db(base), auth_config=AUTH, scan_runner=runner)
    async with TestClient(TestServer(app)) as client:
        job = await _start(client)
        current = await _wait_for_status(client, job["id"], {"failed"})

    assert current["error_message"] == "Unexpected error (RuntimeError)."


# ----------------------------------------------------------------------
# サーバーの停止（CancelledError）
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_server_shutdown_fails_the_unfinished_job_conditionally(tmp_path):
    base = _setup_workspace(tmp_path)
    started = asyncio.Event()
    cancelled: list[str] = []

    async def runner(profile: str, job_id: str) -> int:
        started.set()
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            cancelled.append(job_id)
            raise
        return 0

    app = create_app(base_dir=base, db_path=_db(base), auth_config=AUTH, scan_runner=runner)
    async with TestClient(TestServer(app)) as client:
        job = await _start(client)
        await started.wait()
    # TestClient を出ると、サーバーが停止し、実行中のタスクが取り消される

    assert cancelled == [job["id"]]
    final = SQLiteStateStore(_db(base)).get_job(job["id"])
    assert final["status"] == "failed"
    assert final["error_message"] == "Scan job cancelled during server shutdown."


@pytest.mark.asyncio
async def test_server_shutdown_does_not_overwrite_a_job_that_is_already_finished(tmp_path):
    base = _setup_workspace(tmp_path)
    started = asyncio.Event()
    store = SQLiteStateStore(_db(base))

    async def runner(profile: str, job_id: str) -> int:
        store.finish_job_if_running(job_id, "succeeded", exit_code=0, summary={"url_count": 1})
        started.set()
        await asyncio.sleep(60)
        return 0

    app = create_app(base_dir=base, db_path=_db(base), auth_config=AUTH, scan_runner=runner)
    async with TestClient(TestServer(app)) as client:
        job = await _start(client)
        await started.wait()

    final = store.get_job(job["id"])
    assert final["status"] == "succeeded"
    assert final["error_message"] == ""


@pytest.mark.asyncio
async def test_startup_does_not_fail_unfinished_jobs(tmp_path):
    base = _setup_workspace(tmp_path)
    store = SQLiteStateStore(_db(base))
    owned_by_a_live_cli = store.try_create_running_job("jav", trigger_source="cli")

    app = create_app(base_dir=base, db_path=_db(base), auth_config=AUTH)
    async with TestClient(TestServer(app)):
        pass

    assert store.get_job(owned_by_a_live_cli["id"])["status"] == "running"


# ----------------------------------------------------------------------
# 一覧・取得で時間切れのジョブを failed にする
# ----------------------------------------------------------------------


def _insert_job(db: Path, job_id: str, profile: str, started_at: str, status: str = "running") -> None:
    SQLiteStateStore(db)  # DB（最新のスキーマ）がなければ作る
    conn = sqlite3.connect(str(db))
    try:
        conn.execute(
            "INSERT INTO scan_jobs (id, profile, status, trigger_source, started_at) VALUES (?, ?, ?, 'web', ?)",
            (job_id, profile, status, started_at),
        )
        conn.commit()
    finally:
        conn.close()


@pytest.mark.asyncio
async def test_list_and_get_fail_stale_jobs_before_returning(tmp_path):
    base = _setup_workspace(tmp_path)
    store = SQLiteStateStore(_db(base))
    _insert_job(_db(base), "stale-1", "jav", "2000-01-01T00:00:00Z")
    _insert_job(_db(base), "stale-2", "other", "2000-01-01T00:00:00Z")
    fresh = store.try_create_running_job("third", trigger_source="cli")

    app = create_app(base_dir=base, db_path=_db(base), auth_config=AUTH)
    async with TestClient(TestServer(app)) as client:
        listed = await (await client.get("/api/profiles/jav/scans", headers=HEADERS)).json()
        assert [(j["id"], j["status"]) for j in listed["jobs"]] == [("stale-1", "failed")]
        assert "timed out" in listed["jobs"][0]["error_message"]

        got = await (await client.get("/api/scans/stale-2", headers=HEADERS)).json()
        assert got["job"]["status"] == "failed" and "timed out" in got["job"]["error_message"]

        # 時間切れでないジョブには触れない
        got_fresh = await (await client.get(f"/api/scans/{fresh['id']}", headers=HEADERS)).json()
        assert got_fresh["job"]["status"] == "running"
        assert (await client.get("/api/scans/no-such-job", headers=HEADERS)).status == 404


@pytest.mark.asyncio
async def test_stale_job_no_longer_blocks_a_new_scan(tmp_path):
    base = _setup_workspace(tmp_path)
    _insert_job(_db(base), "stale-jav", "jav", "2000-01-01T00:00:00Z")

    async def runner(profile: str, job_id: str) -> int:
        return 0

    app = create_app(base_dir=base, db_path=_db(base), auth_config=AUTH, scan_runner=runner)
    async with TestClient(TestServer(app)) as client:
        job = await _start(client)
        assert (await (await client.get("/api/scans/stale-jav", headers=HEADERS)).json())["job"]["status"] == "failed"
        assert job["id"] != "stale-jav"


# ----------------------------------------------------------------------
# 取り消し API
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cancel_api_fails_the_running_job_and_the_owner_is_not_overwritten(tmp_path):
    base = _setup_workspace(tmp_path)
    started = asyncio.Event()
    release = asyncio.Event()
    store = SQLiteStateStore(_db(base))
    touched_after_cancel: list[bool] = []

    async def runner(profile: str, job_id: str) -> int:
        started.set()
        await release.wait()
        # 持ち主の CLI は、次の時刻の更新で、ジョブを失ったことに気づく
        touched_after_cancel.append(store.touch_job(job_id))
        return 83

    app = create_app(base_dir=base, db_path=_db(base), auth_config=AUTH, scan_runner=runner)
    async with TestClient(TestServer(app)) as client:
        job = await _start(client)
        await started.wait()

        res = await client.post(f"/api/scans/{job['id']}/cancel", headers=HEADERS)
        assert res.status == 200
        body = await res.json()
        assert body["job"]["id"] == job["id"]
        assert body["job"]["status"] == "cancelled"
        assert "cancelled" in body["job"]["error_message"]

        # 持ち主の終了は待たずに応答している。終わったあとも、サーバーは取り消しの記録を上書きしない
        release.set()
        await asyncio.sleep(0.2)
        final = await _wait_for_status(client, job["id"], {"cancelled"})

    assert touched_after_cancel == [False]
    assert "cancelled" in final["error_message"]
    assert final["exit_code"] is None


@pytest.mark.asyncio
async def test_cancel_api_returns_404_for_a_missing_job_and_409_for_a_finished_job(tmp_path):
    base = _setup_workspace(tmp_path)
    store = SQLiteStateStore(_db(base))
    done = store.try_create_running_job("jav", trigger_source="cli")
    store.finish_job(done["id"], "succeeded", exit_code=0, summary={"url_count": 1})

    app = create_app(base_dir=base, db_path=_db(base), auth_config=AUTH)
    async with TestClient(TestServer(app)) as client:
        missing = await client.post("/api/scans/no-such-job/cancel", headers=HEADERS)
        assert missing.status == 404
        assert await missing.json() == {"error": "job_not_found"}

        finished = await client.post(f"/api/scans/{done['id']}/cancel", headers=HEADERS)
        assert finished.status == 409
        assert await finished.json() == {"error": "job_not_cancellable"}

        again = await client.post(f"/api/scans/{done['id']}/cancel", headers=HEADERS)
        assert again.status == 409

    # 終わっていたジョブは変わらない
    assert store.get_job(done["id"])["status"] == "succeeded"


@pytest.mark.asyncio
async def test_cancel_api_requires_authentication(tmp_path):
    base = _setup_workspace(tmp_path)
    store = SQLiteStateStore(_db(base))
    running = store.try_create_running_job("jav", trigger_source="cli")

    app = create_app(base_dir=base, db_path=_db(base), auth_config=AUTH)
    async with TestClient(TestServer(app)) as client:
        no_auth = await client.post(f"/api/scans/{running['id']}/cancel")
        assert no_auth.status == 401
        wrong = await client.post(f"/api/scans/{running['id']}/cancel", headers={"Authorization": "Bearer nope"})
        assert wrong.status == 401

    assert store.get_job(running["id"])["status"] == "running"


@pytest.mark.asyncio
async def test_cancel_api_follows_the_base_path(tmp_path):
    base = _setup_workspace(tmp_path)
    store = SQLiteStateStore(_db(base))
    running = store.try_create_running_job("jav", trigger_source="cli")

    app = create_app(base_dir=base, db_path=_db(base), auth_config=AUTH, base_path="/wcm")
    async with TestClient(TestServer(app)) as client:
        assert (await client.post(f"/wcm/api/scans/{running['id']}/cancel")).status == 401
        ok = await client.post(f"/wcm/api/scans/{running['id']}/cancel", headers=HEADERS)
        assert ok.status == 200

    assert store.get_job(running["id"])["status"] == "cancelled"


# ----------------------------------------------------------------------
# 既定の runner: 環境変数 WCM_JOB_ID を渡す・停止時は CLI を終わらせる
# ----------------------------------------------------------------------


def _write_fake_cli(base: Path, body: str) -> None:
    script = base / "src" / "web-cheackerV3.py"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(body, encoding="utf-8")


@pytest.mark.asyncio
async def test_default_runner_passes_the_job_id_in_the_environment_and_only_the_profile_as_argument(tmp_path):
    out = tmp_path / "out.json"
    _write_fake_cli(
        tmp_path,
        "import json, os, sys\n"
        f"open({str(out)!r}, 'w', encoding='utf-8').write(json.dumps("
        "{'argv': sys.argv[1:], 'job': os.environ.get('WCM_JOB_ID'), 'db': os.environ.get('WCM_DB_PATH')}))\n"
        "sys.exit(7)\n",
    )
    db = tmp_path / "data" / "x.db"

    code = await server._default_subprocess_runner(tmp_path, "jav", "job-123", db)

    assert code == 7
    assert json.loads(out.read_text(encoding="utf-8")) == {"argv": ["jav"], "job": "job-123", "db": str(db)}


def _process_exists(pid: int) -> bool:
    if sys.platform == "win32":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True, check=False)
        return str(pid) in out.stdout
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


@pytest.mark.asyncio
async def test_default_runner_terminates_the_cli_when_cancelled(tmp_path):
    pid_file = tmp_path / "pid.txt"
    _write_fake_cli(
        tmp_path,
        f"import os, time\nopen({str(pid_file)!r}, 'w').write(str(os.getpid()))\ntime.sleep(120)\n",
    )

    task = asyncio.create_task(server._default_subprocess_runner(tmp_path, "jav", "job-1"))
    for _ in range(300):
        if pid_file.exists() and pid_file.read_text():
            break
        await asyncio.sleep(0.05)
    pid = int(pid_file.read_text())

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    # CLI のプロセスが終わっている（Windows では terminate が強制終了、POSIX では SIGTERM）
    for _ in range(100):
        if not _process_exists(pid):
            break
        await asyncio.sleep(0.05)
    assert not _process_exists(pid)


class _StubbornProcess:
    """terminate では終わらず、kill で終わるプロセスの代わり。"""

    def __init__(self) -> None:
        self.returncode: int | None = None
        self.calls: list[str] = []
        self.stopped = asyncio.Event()
        self.stops_on_terminate = False

    def terminate(self) -> None:
        self.calls.append("terminate")
        if self.stops_on_terminate:
            self.returncode = 0
            self.stopped.set()

    def kill(self) -> None:
        self.calls.append("kill")
        self.returncode = -9
        self.stopped.set()

    async def wait(self) -> int:
        await self.stopped.wait()
        assert self.returncode is not None
        return self.returncode


@pytest.mark.asyncio
async def test_stop_process_kills_a_process_that_ignores_terminate(monkeypatch):
    monkeypatch.setattr(server, "RUNNER_TERMINATE_WAIT_SECONDS", 0.05)
    proc = _StubbornProcess()

    await server._stop_process(proc)  # type: ignore[arg-type]

    assert proc.calls == ["terminate", "kill"]


@pytest.mark.asyncio
async def test_stop_process_does_not_kill_a_process_that_stops_after_terminate(monkeypatch):
    monkeypatch.setattr(server, "RUNNER_TERMINATE_WAIT_SECONDS", 5.0)
    proc = _StubbornProcess()
    proc.stops_on_terminate = True

    await server._stop_process(proc)  # type: ignore[arg-type]

    assert proc.calls == ["terminate"]
