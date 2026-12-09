"""UTC ISO 8601 時刻文字列の生成および旧日時形式のパースを行うユーティリティ。"""

from __future__ import annotations

from datetime import datetime, timezone
import logging
import re

logger = logging.getLogger(__name__)

DEFAULT_DATETIME = "1970-01-01T00:00:00Z"

LEGACY_DATE_FORMATS = [
    (re.compile(r"^\d{4}\d{2}\d{2} \d{2}:\d{2}:\d{2}$"), "%Y%m%d %H:%M:%S"),
    (re.compile(r"^\d{4}\d{2}\d{2} \d{2}:\d{2}$"), "%Y%m%d %H:%M"),
    (re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$"), "%Y-%m-%d %H:%M:%S"),
    (re.compile(r"^\d{4}/\d{2}/\d{2} \d{2}:\d{2}$"), "%Y/%m/%d %H:%M"),
    (re.compile(r"^\d{4}-\d{2}-\d{2}$"), "%Y-%m-%d"),
    (re.compile(r"^\d{2}/\d{2}/\d{4}$"), "%m/%d/%Y"),
    (re.compile(r"^\d{4}/\d{2}/\d{2}$"), "%Y/%m/%d"),
    (re.compile(r"^\d{2}-\d{2}-\d{4}$"), "%d-%m-%Y"),
    (re.compile(r"^\d{2}:\d{2}:\d{2}$"), "%H:%M:%S"),
    (re.compile(r"^\d{2}:\d{2}$"), "%H:%M"),
]


def utc_now_iso() -> str:
    """現在時刻を UTC ISO 8601 形式（末尾 Z）で返す。"""
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


# 既存コード・テストとの後方互換用エイリアス
get_Strdatetime = utc_now_iso


def safe_parse_datetime(date_str: str) -> datetime:
    """ISO 8601 を優先し、旧フォーマットへフォールバックして UTC の aware datetime を返す。"""
    if not date_str or not isinstance(date_str, str):
        return datetime(1970, 1, 1, tzinfo=timezone.utc)

    try:
        if date_str.endswith("Z"):
            return datetime.fromisoformat(date_str[:-1] + "+00:00")
        parsed = datetime.fromisoformat(date_str)
        # タイムゾーンなし文字列（例: "2024-01-02 03:04:05"）は UTC として扱い aware 比較の TypeError を防ぐ
        return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)
    except ValueError:
        pass

    for pattern, fmt in LEGACY_DATE_FORMATS:
        if pattern.match(date_str):
            try:
                return datetime.strptime(date_str, fmt).replace(tzinfo=timezone.utc)
            except ValueError:
                continue

    logger.warning(f"Could not parse datetime string '{date_str}'. Using default.")
    return datetime(1970, 1, 1, tzinfo=timezone.utc)
