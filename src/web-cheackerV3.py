"""Web 更新チェッカー CLI のエントリーポイント。実処理は ``src/scanner/`` 配下へ分割している。"""

from __future__ import annotations

import os
import sys

# `python src/web-cheackerV3.py` として実行された場合でも src/ 配下を import できるよう保証する
_SRC_DIR = os.path.dirname(os.path.abspath(__file__))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from scanner import (  # noqa: E402
    DATA_COLUMNS,
    JOB_ID_ENV,
    JOB_LOST_EXIT_GRACE_SECONDS,
    SCAN_STATE_KEYS,
    DataManager,
    JobHeartbeat,
    NotificationManager,
    User,
    main,
    process_url_async,
    run_cli,
    state_db_path,
)
from utils.datetime_utils import get_Strdatetime, safe_parse_datetime  # noqa: E402

__all__ = [
    "DATA_COLUMNS",
    "JOB_ID_ENV",
    "JOB_LOST_EXIT_GRACE_SECONDS",
    "SCAN_STATE_KEYS",
    "DataManager",
    "JobHeartbeat",
    "NotificationManager",
    "User",
    "get_Strdatetime",
    "main",
    "process_url_async",
    "run_cli",
    "safe_parse_datetime",
    "state_db_path",
]

if __name__ == "__main__":
    raise SystemExit(run_cli())
