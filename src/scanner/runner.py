"""スキャン実行全体（レガシー取り込み・ブラウザ制御・スクショ・通知・終了コード）の進行役。"""

from __future__ import annotations

import asyncio
from datetime import datetime
import logging
import os
import shutil
import sys
import tempfile
from typing import Any

import pandas as pd
from playwright.async_api import async_playwright

from content_extractor import save_screenshot
from storage import (
    ConfigFileUnreadableError,
    JobLostError,
    JobNotOwnedError,
    ScanAlreadyRunningError,
    SchemaError,
    SQLiteStateStore,
    UrlFileUnreadableError,
)
from utils.setup_logger import setup_logger

from .job_runner import JobHeartbeat, _acquire_job, _finish_job, _require_job_running
from .notifier import NotificationManager
from .profile import User, state_db_path
from .state_manager import DataManager
from .worker import process_url_async

logger = logging.getLogger("web-cheacker")


def _cleanup_temp_dir(temp_dir: str) -> None:
    """一時フォルダが存在する場合は削除する。"""
    if os.path.isdir(temp_dir):
        shutil.rmtree(temp_dir)


def _configure_runtime() -> None:
    """CLI 本番実行時のみログファイル生成と pandas 表示オプションを設定する（import 副作用を防ぐ）。"""
    pd.set_option("display.max_rows", None)
    pd.set_option("display.max_columns", None)
    formatted_now = datetime.now().strftime("%Y%m%d_%H%M%S")
    setup_logger("web-cheacker", log_file=f"./log/web-chk_{formatted_now}.log")


async def main() -> None:
    # 使い方: python web-cheackerV3.py [ユーザー名]（省略時は jav）
    profile = sys.argv[1] if len(sys.argv) > 1 else "jav"
    store = SQLiteStateStore(state_db_path())
    # プロファイルの config.yaml は、最初の一度だけ DB へ取り込む（ADR-004 2.4）。読めなければ止まる（終了コード 81）。
    # 設定を読む User より前に取り込む（取り込みの前に読むと、共通の設定で動いてしまうため）
    config_import = store.import_config_file_once(profile, os.path.join("users", profile, "config.yaml"))
    if config_import.status == "imported":
        logger.info(
            f"Imported legacy config file: from_file={config_import.from_file}, "
            f"defaulted={config_import.defaulted}, kept={config_import.kept_existing}, "
            f"renamed_to={config_import.renamed_to}"
        )
    user = User(profile, store)
    config = user.config
    notification_manager = NotificationManager(user)

    import_result = store.import_url_file_once(profile, user.data_file_path)
    if import_result.status == "imported":
        logger.info(
            f"Imported legacy URL file: inserted={import_result.inserted}, updated={import_result.updated}, "
            f"kept={import_result.kept}, skipped={import_result.skipped_invalid}, "
            f"renamed_to={import_result.renamed_to}"
        )

    # スキャンの前に、ジョブを確保する（ADR-004 2.6）。すでに実行中なら終了コード 82、引き継げなければ 83
    job_id = _acquire_job(store, profile)
    current_task = asyncio.current_task()
    assert current_task is not None
    heartbeat = JobHeartbeat(store, job_id, asyncio.get_running_loop(), current_task)
    heartbeat.start()

    # 終わり方の既定は「中断」。KeyboardInterrupt・取り消し・強制終了でも、finally でジョブを failed にする
    status, exit_code, error_message = "failed", None, "Scan interrupted."
    summary: dict | None = None
    try:
        # 実行ごとに隔離された一時フォルダを作成する（設定値のパスは削除対象にしない）
        temp_dir = tempfile.mkdtemp(prefix="wcm_temp_")
        await _scan(store, profile, job_id, user, config, notification_manager, temp_dir)
        status, exit_code, error_message = "succeeded", 0, ""
        summary = {"url_count": len(store.list_urls(profile))}
    except asyncio.CancelledError:
        if heartbeat.lost:
            error_message = "Scan job was lost (cancelled or timed out)."
            raise JobLostError(job_id) from None
        raise
    except JobLostError:
        error_message = "Scan job was lost (cancelled or timed out)."
        raise
    except Exception as e:
        exit_code, error_message = 1, f"Scan failed ({type(e).__name__})."
        raise
    finally:
        heartbeat.stop()
        _finish_job(store, job_id, status, exit_code, error_message, summary)


async def _scan(
    store: SQLiteStateStore,
    profile: str,
    job_id: str,
    user: User,
    config: dict,
    notification_manager: NotificationManager,
    temp_dir: str,
) -> None:
    """スキャン本体。結果の保存はジョブの ID を付けて行い、メールを送る直前にジョブが running かを確かめる。"""
    try:
        data_manager = DataManager(store, profile, job_id)
        error_list: list[list[Any]] = []

        worker_count = config.get("scan", {}).get("worker_threads", 2)
        semaphore = asyncio.Semaphore(worker_count)
        logger.info(f"Starting {worker_count} async workers...")

        diff_urls: list[str] = []
        email_image_list: list[str | None] = []
        permanent_image_list: list[str | None] = []

        # ブラウザは1回の実行で1つだけ起動し、スキャンとスクリーンショットで共有する
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            try:
                tasks = []
                for index, row in data_manager.df.iterrows():
                    if "url" in row and row["url"]:
                        task = asyncio.create_task(
                            process_url_async(row["url"], index, data_manager, error_list, config, semaphore, browser)
                        )
                        tasks.append(task)

                if tasks:
                    await asyncio.gather(*tasks)
                logger.info("All async workers have finished.")

                # スキャン結果は、後続の処理（スクリーンショット・通知）で失敗しても失われないよう先に保存する
                data_manager.save_data()
                diff_urls = data_manager.chk_diff()

                ss_config = config.get("screenshot", {})
                if diff_urls and ss_config.get("enabled", False):
                    perm_dir = user.image_dir_path
                    email_width = ss_config.get("email_width", 500)
                    perm_width = ss_config.get("permanent_width", 1920)

                    logger.info(f"Generating screenshots for email to {temp_dir}...")
                    email_image_list = await save_screenshot(
                        browser, url_list=diff_urls, save_dir=temp_dir, width=email_width
                    )

                    logger.info(f"Generating screenshots for permanent storage to {perm_dir}...")
                    permanent_image_list = await save_screenshot(
                        browser, url_list=diff_urls, save_dir=perm_dir, width=perm_width
                    )
            finally:
                await browser.close()

        if permanent_image_list:
            for i, url in enumerate(diff_urls):
                if i < len(permanent_image_list):
                    image_path = permanent_image_list[i]
                    if image_path:
                        data_manager.update_image_filename(url, image_path)

        data_manager.save_data()

        _require_job_running(store, job_id)
        await notification_manager.send_update_notification(diff_urls, email_image_list)

        if error_list:
            logger.info("-------- ERROR list output -----------")
            for error_msg in error_list:
                logger.warning(error_msg)

        _require_job_running(store, job_id)
        notification_manager.send_error_notification(error_list)

        logger.info(f"{data_manager.df}")
    finally:
        _cleanup_temp_dir(temp_dir)


def run_cli() -> int:
    """CLI 実行エントリポイント。ロガー初期化後に実行し、定義済みエラーは専用終了コードを返す。"""
    _configure_runtime()
    try:
        asyncio.run(main())
    except (
        SchemaError,
        UrlFileUnreadableError,
        ConfigFileUnreadableError,
        ScanAlreadyRunningError,
        JobNotOwnedError,
        JobLostError,
    ) as exc:
        if isinstance(exc, ScanAlreadyRunningError):
            message = f"このプロファイルのスキャンはすでに実行中です（実行中のジョブの ID: {exc.job_id}）。"
        elif isinstance(exc, JobNotOwnedError):
            message = f"スキャンのジョブを引き継げませんでした（ジョブの ID: {exc.job_id}）。{exc}"
        elif isinstance(exc, JobLostError):
            message = (
                f"スキャンのジョブを失いました（ジョブの ID: {exc.job_id}）。"
                "取り消されたか、時間切れで終了されたため、結果の保存とメールの送信をせずに終わります。"
            )
        else:
            message = str(exc)
        logger.error(message)
        print(f"エラー: {message}", file=sys.stderr)
        return int(exc.exit_code)
    return 0
