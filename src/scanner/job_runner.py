"""スキャンジョブの所有権確保・別スレッドハートビート・終了処理を行うモジュール（ADR-004 2.6）。"""

from __future__ import annotations

import asyncio
import logging
import os
import threading

from storage import JobLostError, SQLiteStateStore, sqlite_store
from storage.exit_codes import EXIT_JOB_LOST

logger = logging.getLogger("web-cheacker")

JOB_ID_ENV = "WCM_JOB_ID"
# ジョブを失ってメインのタスクを取り消したあと、プロセスがこの時間たっても終わらないときに強制終了する
JOB_LOST_EXIT_GRACE_SECONDS = 30.0


def _force_exit(code: int) -> None:
    """後始末をせずにプロセスを終える。ジョブを失ったあともメインのタスクが止まらないときだけ使う。"""
    os._exit(code)


class JobHeartbeat:
    """持っているジョブの生きていることを示す時刻を別のスレッドで定期的に更新する（ADR-004 2.6）。"""

    def __init__(
        self,
        store: SQLiteStateStore,
        job_id: str,
        loop: asyncio.AbstractEventLoop,
        task: asyncio.Task,
        interval: float | None = None,
        grace: float | None = None,
    ) -> None:
        self.store = store
        self.job_id = job_id
        self.loop = loop
        self.task = task
        # 定数は呼び出しのたびに読む（テストで短く差し替えられるように）
        self.interval = sqlite_store.JOB_HEARTBEAT_INTERVAL_SECONDS if interval is None else interval
        self.grace = JOB_LOST_EXIT_GRACE_SECONDS if grace is None else grace
        self.lost = False
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name=f"job-heartbeat-{job_id}", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(timeout=5.0)

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                alive = self.store.touch_job(self.job_id)
            except Exception as e:  # noqa: BLE001 - DB が一時的に使えないだけではジョブを失ったとはみなさない
                logger.warning(f"Could not update the job heartbeat ({type(e).__name__}); will retry.")
                continue
            if alive:
                continue
            logger.error(f"Scan job '{self.job_id}' was lost (cancelled or timed out). Stopping the scan.")
            self.lost = True
            try:
                self.loop.call_soon_threadsafe(self.task.cancel)
            except RuntimeError:
                return
            if not self._stop.wait(self.grace):
                logger.error(f"The scan did not stop within {self.grace} seconds; forcing exit.")
                _force_exit(EXIT_JOB_LOST)
            return


def _acquire_job(store: SQLiteStateStore, profile: str) -> str:
    """スキャンのジョブを確保して ID を返す。"""
    env_job_id = os.environ.get(JOB_ID_ENV)
    if env_job_id:
        job = store.adopt_job(env_job_id, profile)
        logger.info(f"Adopted scan job '{job['id']}' started by the Web API.")
    else:
        job = store.try_create_running_job(profile, "cli")
        logger.info(f"Registered scan job '{job['id']}' (direct run).")
    return str(job["id"])


def _require_job_running(store: SQLiteStateStore, job_id: str) -> None:
    """ジョブが running でなければ ``JobLostError``。メールを送る直前に確かめる。"""
    if not store.is_job_running(job_id):
        raise JobLostError(job_id)


def _finish_job(
    store: SQLiteStateStore,
    job_id: str,
    status: str,
    exit_code: int | None,
    error_message: str,
    summary: dict | None,
) -> None:
    """ジョブを終える。すでに終わっていても（failed にされた、取り消された）エラーにしない。"""
    try:
        updated = store.finish_job_if_running(
            job_id, status, exit_code=exit_code, error_message=error_message, summary=summary
        )
    except Exception:  # noqa: BLE001 - ジョブ記録の失敗で元の例外・終了コードを隠さない
        logger.exception(f"Could not finish scan job '{job_id}'.")
        return
    if updated:
        logger.info(f"Scan job '{job_id}' finished: {status}.")
    else:
        logger.info(f"Scan job '{job_id}' was already finished; its record was left as it is.")
