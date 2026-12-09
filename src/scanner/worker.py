"""単一 URL の非同期スキャン（Quick/Full 判定・タイムアウト監視・エラー記録）を行うワーカー。"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import hashlib
import logging
import traceback

from playwright.async_api import Browser

from content_extractor import extract_main_content, quick_extract_content
from utils.datetime_utils import safe_parse_datetime

from .state_manager import DataManager

logger = logging.getLogger("web-cheacker")


async def process_url_async(
    url: str,
    index_num: int,
    data_manager: DataManager,
    error_list: list,
    config: dict,
    semaphore: asyncio.Semaphore,
    browser: Browser,
) -> None:
    """非同期で単一の URL を処理するワーカー関数（ブラウザインスタンスは呼び出し側と共有）。"""
    async with semaphore:
        try:
            start_time = datetime.now()
            record = data_manager.get_record_as_dict(index_num)

            css_selector_list = record.get("css_selector_list", [])
            full_scan_datetime_str = record.get("full_scan_datetime", "")
            web_page_type = record.get("web_page_type", "")

            diff_days = 99
            if full_scan_datetime_str:
                try:
                    diff_days = (datetime.now(timezone.utc) - safe_parse_datetime(full_scan_datetime_str)).days
                except TypeError:
                    logger.warning(f"Could not parse datetime: {full_scan_datetime_str}")

            rescored_candidate = None
            if css_selector_list and diff_days < 4 and web_page_type:
                logger.info(f"QUICK SCAN URL: {url}, index: {index_num}")
                rescored_candidate = await quick_extract_content(
                    url, browser, css_selector_list=css_selector_list, webtype_str=web_page_type
                )

            if not rescored_candidate:
                logger.info(f"FULL SCAN URL: {url}, index: {index_num}")
                rescored_candidate = await extract_main_content(record["url"], browser, arg_webtype=web_page_type)

                if rescored_candidate:
                    if rescored_candidate.is_empty_result:
                        logger.info(f"Full scan identified {url} as an empty result page.")
                        error_list.append([url, "Empty result page detected"])
                        data_manager.clear_scan_data(index_num)
                        return
                    data_manager.update_full_scan_timestamp(index_num)
                else:
                    logger.info("Full scan returned None")
                    error_list.append([url, "Full scan returned None"])
                    data_manager.clear_scan_data(index_num)
                    return

            if rescored_candidate:
                new_hash = hashlib.sha256(str(rescored_candidate.links).encode()).hexdigest()
                if rescored_candidate.is_empty_result:
                    logger.info(f"Quick scan identified {url} as an empty result page.")
                    error_list.append([url, "Empty result page detected"])
                    data_manager.clear_scan_data(index_num)
                    return
                if not web_page_type or record["result_vl"] != new_hash:
                    data_manager.update_scan_result(index_num, rescored_candidate, new_hash=new_hash)
                else:
                    data_manager.update_scan_metadata(index_num, rescored_candidate)
            else:
                logger.error(f"Scan process resulted in None for URL: {url}")
                error_list.append([url, "Scan process resulted in None"])
                data_manager.clear_scan_data(index_num)

            duration = (datetime.now() - start_time).total_seconds()
            timeout_sec = config.get("scan", {}).get("timeout_per_url", 60)
            if duration > timeout_sec:
                timeout_msg = f"Processing time exceeded {timeout_sec} sec -> {duration:.2f} sec"
                logger.warning(f"TIMEOUT for {url}: {timeout_msg}")
                error_list.append([url, timeout_msg])

        except Exception as e:  # noqa: BLE001 - バッチ境界: 1 URL の失敗で他 URL の監視を止めないため、記録して継続する
            tb = traceback.extract_tb(e.__traceback__)
            last_entry = tb[-1]
            logger.exception(f"Error processing URL {url}: {e} at line {last_entry.lineno}")
            error_list.append([url, e, last_entry.line, last_entry.lineno])
