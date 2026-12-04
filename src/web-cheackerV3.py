import asyncio
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
import html
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import traceback
from typing import Any

import pandas as pd
from playwright.async_api import Browser, async_playwright
import requests
import yaml

# +----------------------------------------------------------------
# + my module imports
# +----------------------------------------------------------------
from content_extractor import DOMTreeSt, extract_main_content, quick_extract_content, save_screenshot
from mail import send_email
from storage import (
    ConfigFileUnreadableError,
    JobLostError,
    JobNotOwnedError,
    ScanAlreadyRunningError,
    SchemaError,
    SQLiteStateStore,
    UrlFileUnreadableError,
    sqlite_store,
)
from storage.exit_codes import EXIT_JOB_LOST
from text_struct import text_struct
from utils import util_str
from utils.setup_logger import setup_logger

# +----------------------------------------------------------------
# + Constant definition
# +----------------------------------------------------------------
SCRIPT_PATH = os.path.dirname(os.path.abspath(__file__))
SAVE_CSV_DIR_PATH = os.path.join(SCRIPT_PATH, "./data/cheacker_url.csv")
SAVE_JSON_DIR_PATH = os.path.join(SCRIPT_PATH, "./data/json/")
USER_DIR_PATH = os.path.join(SCRIPT_PATH, "./user")

# カレントディレクトリをpythonパスに追加する
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

# +----------------------------------------------------------------
# pandas option
# +----------------------------------------------------------------
# 表示オプションを変更して、すべての行と列を表示する
pd.set_option("display.max_rows", None)
pd.set_option("display.max_columns", None)


# +----------------------------------------------------------------
# logging settings
# +----------------------------------------------------------------
LOGGER_DATEFORMAT = "%Y%m%d_%H%M%S"
nowtime = datetime.now()
formatted_now = nowtime.strftime(LOGGER_DATEFORMAT)

logger = setup_logger("web-cheacker", log_file=f"./log/web-chk_{formatted_now}.log")

logger.debug(SCRIPT_PATH)


# +----------------------------------------------------------------
# + User class
# +----------------------------------------------------------------
class User:
    def __init__(self, directory, store: SQLiteStateStore | None = None):
        util_str.ensure_dir("./users/")

        self.profile = directory
        self.directory = os.path.join("users", directory)

        # 旧 cheacker_url.json の場所。URL の状態は SQLite が正本で、このファイルは最初の1回だけ取り込む（ADR-004 2.4）
        self.data_file_path = os.path.join(self.directory, "cheacker_url.json")
        self.data_file_path = os.path.abspath(self.data_file_path)
        self.data_file_path = self.data_file_path.replace(r"\\", "/")

        self.json_dir_path = os.path.join(self.directory, "json/")
        self.image_dir_path = os.path.join(self.directory, "data", "images")

        util_str.ensure_dir(self.json_dir_path)
        util_str.ensure_dir(self.image_dir_path)

        self.load_app_config(store)
        self.yaml_file = None
        if self.email_enabled:
            self.load_mail_settings()

    @property
    def notification_config(self) -> dict:
        """`notification` セクションを返す。未設定・null・非dictの場合は空dict。"""
        section = self.config.get("notification")
        return section if isinstance(section, dict) else {}

    @property
    def email_enabled(self) -> bool:
        """メール通知が有効（`notification.type == "email"`）か。"""
        return self.notification_config.get("type", "none") == "email"

    # mail settings
    def load_mail_settings(self):
        config_pass = os.path.join(self.directory, "mail.yaml")
        logger.debug(config_pass)

        with open(config_pass) as f:
            self.yaml_file = yaml.safe_load(f)

    def load_app_config(self, store: SQLiteStateStore | None = None):
        """アプリケーションの設定を、節ごとに解決して読み込む（ADR-004 2.4）。

        節ごとに、SQLite のプロファイルの行（値が NULL でなければ）、共通設定（`users/config.yaml`、毎回読む）、
        空、の順に選ぶ。プロファイルの `config.yaml` は、スキャンの開始時に一度だけ DB へ取り込む（`main`）。
        `self.config` は、どこにも書かれていない節を含まない「節 → 項目」の辞書で、使う側が既定値を使う。
        """
        if store is None:
            store = SQLiteStateStore(state_db_path())
        common_config_path = os.path.join(os.path.dirname(os.path.normpath(self.directory)), "config.yaml")
        resolved = store.get_profile_config(self.profile, common_config_path)
        self.config = resolved.config
        sources = ", ".join(f"{name}={section.source}" for name, section in resolved.sections.items())
        if resolved.source == "default":
            logger.warning(
                f"No app config for profile '{self.profile}' in the database or {common_config_path}. "
                "Using default behaviors."
            )
        else:
            logger.info(f"Loaded app config for profile '{self.profile}' ({sources})")

    def send_resultmail(self, body, body_type, image_list=None):
        if image_list is None:
            image_list = []
        if self.yaml_file is not None:
            send_email(
                self.yaml_file,
                self.yaml_file["gmail"]["receiver_mail"],
                body=body,
                body_type=body_type,
                image_list=image_list,
            )

        else:
            logger.warning("not send mail")


# +----------------------------------------------------------------
# + NotificationManager class
# +----------------------------------------------------------------
class NotificationManager:
    def __init__(self, user: User):
        self.user = user
        self.config = user.config

    async def send_update_notification(self, diff_urls: list, image_list: list):
        if not diff_urls:
            return

        logger.info(f"Processing update notifications for {len(diff_urls)} URLs...")

        if not self.user.email_enabled:
            logger.info("Email notification is disabled in config. Skipping.")
            return

        # メール本文の生成と送信
        logger.info("Generating HTML body for email...")
        body = text_struct.generate_html(diff_urls, image_list)
        logger.info("Sending update notification email...")
        self.user.send_resultmail(body, body_type="html", image_list=image_list)

    def send_error_notification(self, error_list: list):
        if not error_list:
            return

        logger.info(f"Processing error notifications for {len(error_list)} errors...")

        if not self.user.email_enabled or not self.user.notification_config.get("notify_on_error", False):
            logger.info("Error notification via email is disabled in config. Skipping.")
            return

        error_body_lines = ["<h1>Web Checker Error Report</h1>", "<ul>"]
        for error_msg in error_list:
            error_body_lines.append(f"<li>{html.escape(str(error_msg))}</li>")
        error_body_lines.append("</ul>")

        logger.info("Sending error report email...")
        self.user.send_resultmail("\n".join(error_body_lines), body_type="html")


# +----------------------------------------------------------------
# + json function
# +----------------------------------------------------------------
def save_json(data: dict, url: str, directory=SAVE_JSON_DIR_PATH):
    """
    辞書型のデータをJSONファイルとして保存する

    Args:
        data (dict): 保存するデータ
        url (str): データに対応するURL
        directory (str): JSONファイルを保存するディレクトリのパス
    Retrun:
        None
    """
    domain = util_str.sanitize_filename_part(util_str.get_domain(url)) or "unknown"
    file_path = os.path.join(directory, f"{domain}.json")
    util_str.ensure_file(file_path)  # ファイルを作成または取得する

    with open(file_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=4)


# +----------------------------------------------------------------
# datetime edit function
# +----------------------------------------------------------------
# New standard for datetime strings, compliant with ISO 8601.
DEFAULT_DATETIME = "1970-01-01T00:00:00Z"
# Legacy format definitions for backward compatibility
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


def get_Strdatetime() -> str:
    """Returns the current time as a UTC ISO 8601 string."""
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def safe_parse_datetime(date_str: str) -> datetime:
    """
    Safely parse a datetime string, trying ISO 8601 first, then falling back to legacy formats.
    Returns a timezone-aware datetime object (UTC).
    """
    if not date_str or not isinstance(date_str, str):
        return datetime(1970, 1, 1, tzinfo=timezone.utc)

    # Try ISO 8601 format (handles 'Z' and timezone offsets)
    try:
        if date_str.endswith("Z"):
            return datetime.fromisoformat(date_str[:-1] + "+00:00")
        parsed = datetime.fromisoformat(date_str)
        # タイムゾーンなし（例: "2024-01-02 03:04:05"）は UTC として扱う。naive のままだと
        # 呼び出し側の aware 同士の減算が TypeError になり、常にFullスキャンへ倒れてしまう。
        return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)
    except ValueError:
        pass  # Not ISO format, fall through to legacy

    # Fallback to legacy format detection
    for pattern, fmt in LEGACY_DATE_FORMATS:
        if pattern.match(date_str):
            try:
                # Assume legacy formats are naive, make them UTC
                return datetime.strptime(date_str, fmt).replace(tzinfo=timezone.utc)
            except ValueError:
                continue

    logger.warning(f"Could not parse datetime string '{date_str}'. Using default.")
    return datetime(1970, 1, 1, tzinfo=timezone.utc)


# +----------------------------------------------------------------
#   Last-Modified function
# +----------------------------------------------------------------
def get_last_modified(url: str) -> str | None:
    """
    URLのLast-Modifiedヘッダを取得し、単純な文字列として返す。
    タイムゾーンは考慮せず、日付と時刻の文字列表現として扱う。
    """
    try:
        # タイムアウトを設定して、応答がない場合に長時間待たないようにする
        response = requests.head(url, timeout=10)
        response.raise_for_status()  # 200番台以外のステータスコードで例外を発生

        last_modified_header = response.headers.get("Last-Modified")
        if last_modified_header:
            # 例: "Wed, 21 Oct 2015 07:28:00 GMT" -> datetimeオブジェクトに変換
            dt_object = parsedate_to_datetime(last_modified_header)
            # datetimeオブジェクトを単純な文字列にフォーマットして返す
            return dt_object.strftime("%Y-%m-%d %H:%M:%S")

    except requests.RequestException as e:
        logger.debug(f"Could not get Last-Modified for {url}: {e}")
    except (TypeError, ValueError) as e:
        logger.debug(f"Could not parse Last-Modified header for {url}: {e}")

    return None


# + ----------------------------------------------------------------
#  remove encoded chars
# + ----------------------------------------------------------------
def remove_encoded_chars(url):
    encoded_pattern = r"%[0-9A-F]{2}"
    cleaned_url = re.sub(encoded_pattern, "", url)
    return cleaned_url


# +----------------------------------------------------------------
# csv function
# +----------------------------------------------------------------

CSV_COLUMN = {
    "url": 0,  # scraping url
    "run_code": 1,  # datetime for code of the run for
    "result_vl": 2,
    "updated_datetime": 3,
    "full_scan_datetime": 4,
    "css_selector_list": 5,
    "web_page_type": 6,
}


# スキャンが書く項目。save_data は、この項目が読み込み時や前回の保存時から変わった行だけを書く
SCAN_STATE_KEYS = (
    "url",
    "result_vl",
    "updated_datetime",
    "full_scan_datetime",
    "css_selector_list",
    "web_page_type",
    "image_filename",
)
DATA_COLUMNS = ("id", "url", "run_code", *SCAN_STATE_KEYS[1:])


class DataManager:
    """URL の状態を `SQLiteStateStore` から読み、スキャン結果の項目だけを URL の行ごとに書く（ADR-004 2.4）。"""

    def __init__(self, store: SQLiteStateStore, profile: str, job_id: str | None = None):
        self.store = store
        self.profile = profile
        # 持っているスキャンのジョブの ID。渡すと、保存のたびに、ジョブが running であることを確かめてから書く
        self.job_id = job_id
        self.lock = threading.Lock()

        rows = store.list_urls(profile)
        self.df = pd.DataFrame([{key: row[key] for key in DATA_COLUMNS} for row in rows], columns=list(DATA_COLUMNS))
        self.df = self.df.fillna({"web_page_type": "", "result_vl": "", "full_scan_datetime": "", "image_filename": ""})
        self.df["css_selector_list"] = self.df["css_selector_list"].apply(lambda x: x if isinstance(x, list) else [])

        self.before_df = self.df.copy()
        self._saved_state = {int(row["id"]): self._scan_state(row) for _, row in self.df.iterrows()}
        logger.info(f"Loaded data:\n{self.df}")

    @staticmethod
    def _scan_state(row) -> dict:
        return {key: (list(row[key]) if key == "css_selector_list" else row[key]) for key in SCAN_STATE_KEYS}

    def get_record_as_dict(self, index: int) -> dict:
        return self.df.loc[index].to_dict()

    def update_record_from_dom_tree(self, index: int, dom_tree: DOMTreeSt):
        record = {
            "result_vl": hashlib.sha256(str(dom_tree.links).encode()).hexdigest(),
            "updated_datetime": get_Strdatetime(),
            "css_selector_list": dom_tree.css_selector_list,
            "web_page_type": dom_tree.web_type,
            "url": dom_tree.url,
        }
        for key, value in record.items():
            self.df.at[index, key] = value
        logger.info(f" ## update ## - index : {index}")

    def update_scan_metadata(self, index: int, dom_tree: DOMTreeSt) -> None:
        """
        セレクタ一覧・ページ種別・URL（リダイレクトや最新ページ追従時の変更）のみを更新する。
        ハッシュ未変化時のFullスキャンや、Quickスキャンでのセレクタ並び替えを保存するために使用する。
        """
        logger.debug(f"Updating with selectors: {dom_tree.css_selector_list}")

        self.df.at[index, "css_selector_list"] = dom_tree.css_selector_list
        self.df.at[index, "web_page_type"] = dom_tree.web_type

        # URLがリダイレクトや最新ページ追従等で変更された場合に対応
        if dom_tree.url != self.df.at[index, "url"]:
            self.df.at[index, "url"] = dom_tree.url

    def update_scan_result(self, index: int, dom_tree: DOMTreeSt, new_hash: str | None = None):
        """
        スキャン成功時の結果をまとめてDataFrameに書き込むメソッド。
        """
        if new_hash is None:
            new_hash = hashlib.sha256(str(dom_tree.links).encode()).hexdigest()

        logger.info(f" ## UPDATE ## - index : {index} - {new_hash}")

        self.df.at[index, "result_vl"] = new_hash
        self.df.at[index, "updated_datetime"] = get_Strdatetime()
        self.update_scan_metadata(index, dom_tree)

    def update_full_scan_timestamp(self, index: int):
        """Fullスキャンのタイムスタンプのみを更新する"""
        self.df.at[index, "full_scan_datetime"] = get_Strdatetime()

    def clear_scan_data(self, index: int):
        """スキャン失敗時に、次回のFullスキャンを促すためにデータをクリアする"""
        logger.warning(f"Clearing scan data for index: {index} to force full scan next time.")
        self.df.at[index, "css_selector_list"] = []
        self.df.at[index, "full_scan_datetime"] = ""

    def update_image_filename(self, url: str, filename: str):
        """Updates the image_filename for a given URL."""
        index = self.df[self.df["url"] == url].index
        if not index.empty:
            # Get just the filename, not the full path
            base_filename = os.path.basename(filename)
            self.df.loc[index, "image_filename"] = base_filename
            logger.info(f"Updated image_filename for {url} to {base_filename}")

    def save_data(self):
        """スキャン結果を保存する。前回の保存から変わった行だけを、URL の行ごとに書く。

        スキャン中に Web で追加された URL は残り、削除された URL は戻らない（行ごとに更新し、全件を書き直さない）。
        """
        with self.lock:
            now = get_Strdatetime()
            updates = []
            states: dict[int, dict] = {}
            for index, row in self.df.iterrows():
                row_id = int(row["id"])
                state = self._scan_state(row)
                states[row_id] = state
                if state != self._saved_state.get(row_id):
                    updates.append({"id": row_id, "run_code": now, **state})
                    self.df.at[index, "run_code"] = now
            if updates:
                if self.job_id is None:
                    self.store.update_scan_results(self.profile, updates)
                else:
                    # ジョブを失っていれば JobLostError で何も書かれない（取り消された、時間切れ）
                    self.store.update_scan_results(self.profile, updates, job_id=self.job_id)
            self._saved_state = states

    def chk_diff(self) -> list:
        # result_vl列を比較して差分を検出
        diff_mask = self.df["result_vl"] != self.before_df["result_vl"]
        diff_urls = self.df.loc[diff_mask, "url"].tolist()
        logger.info(f"Found {len(diff_urls)} updated URLs: {diff_urls}")
        return diff_urls


# csv function end ----------------------------------------------------------------


async def process_url_async(
    url: str,
    index_num: int,
    data_manager: DataManager,
    error_list: list,
    config: dict,
    semaphore: asyncio.Semaphore,
    browser: Browser,
):
    """
    非同期で単一のURLを処理するワーカー関数。
    セマフォを使用して同時実行数を制御します。
    ブラウザは呼び出し側で1つだけ起動したものを共有し、URLごとにコンテキストを作成する。
    """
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
            # Quickスキャン試行
            if css_selector_list and diff_days < 4 and web_page_type:
                logger.info(f"QUICK SCAN URL: {url}, index: {index_num}")
                rescored_candidate = await quick_extract_content(
                    url, browser, css_selector_list=css_selector_list, webtype_str=web_page_type
                )

            # Fullスキャン (Quickスキャンしなかった、または失敗した場合)
            if not rescored_candidate:
                if css_selector_list:
                    # logger.info(f"Quick scan failed. Falling back to FULL SCAN for URL: {url}")
                    pass
                # else:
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

            # 結果処理 (共通)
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

            # タイムアウトチェック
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


DEFAULT_STATE_DB_PATH = os.path.join("data", "web_cheacker.db")


def state_db_path() -> str:
    """URL の状態を持つ SQLite のパス。Web API から起動されたときは、環境変数 WCM_DB_PATH で同じ DB を渡される。"""
    return os.environ.get("WCM_DB_PATH") or DEFAULT_STATE_DB_PATH


def _cleanup_temp_dir(temp_dir: str) -> None:
    """一時フォルダが存在する場合は削除する。"""
    if os.path.isdir(temp_dir):
        shutil.rmtree(temp_dir)


JOB_ID_ENV = "WCM_JOB_ID"
# ジョブを失ってメインのタスクを取り消したあと、プロセスがこの時間たっても終わらないときに、強制的に終える（最後の手段）
JOB_LOST_EXIT_GRACE_SECONDS = 30.0


def _force_exit(code: int) -> None:
    """後始末をせずにプロセスを終える。ジョブを失ったあとも、メインのタスクが止まらないときだけ使う。"""
    os._exit(code)


class JobHeartbeat:
    """持っているジョブの、生きていることを示す時刻を、別のスレッドで定期的に更新する（ADR-004 2.6）。

    asyncio のイベントループとは別のデーモンスレッドで動くため、メインの処理が詰まっても更新は遅れない。
    ``touch_job`` が False を返したら、ジョブを失ったとみなし、メインのタスクを取り消す（``lost`` が True になる）。
    取り消してから ``JOB_LOST_EXIT_GRACE_SECONDS`` たってもプロセスが終わらなければ、終了コード 83 で強制的に終える。
    """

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
            except Exception as e:  # noqa: BLE001 - DB が一時的に使えないだけでは、ジョブを失ったとはみなさない
                logger.warning(f"Could not update the job heartbeat ({type(e).__name__}); will retry.")
                continue
            if alive:
                continue
            logger.error(f"Scan job '{self.job_id}' was lost (cancelled or timed out). Stopping the scan.")
            self.lost = True
            try:
                self.loop.call_soon_threadsafe(self.task.cancel)
            except RuntimeError:
                # イベントループがすでに閉じている。プロセスは終わりかけている
                return
            if not self._stop.wait(self.grace):
                logger.error(f"The scan did not stop within {self.grace} seconds; forcing exit.")
                _force_exit(EXIT_JOB_LOST)
            return


def _acquire_job(store: SQLiteStateStore, profile: str) -> str:
    """スキャンのジョブを確保して ID を返す。

    環境変数 ``WCM_JOB_ID`` があれば（正本サーバーが起動した場合）、そのジョブを引き継ぐ（引き継げなければ
    ``JobNotOwnedError``、終了コード 83）。なければ（直接起動）、``cli`` として登録する（すでに実行中なら
    ``ScanAlreadyRunningError``、終了コード 82）。
    """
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
    store: SQLiteStateStore, job_id: str, status: str, exit_code: int | None, error_message: str, summary: dict | None
) -> None:
    """ジョブを終える。すでに終わっていても（failed にされた、取り消された）エラーにしない。"""
    try:
        updated = store.finish_job_if_running(
            job_id, status, exit_code=exit_code, error_message=error_message, summary=summary
        )
    except Exception:  # noqa: BLE001 - ジョブの記録の失敗で、元の例外・終了コードを隠さない
        logger.exception(f"Could not finish scan job '{job_id}'.")
        return
    if updated:
        logger.info(f"Scan job '{job_id}' finished: {status}.")
    else:
        logger.info(f"Scan job '{job_id}' was already finished; its record was left as it is.")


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
        # 件数は、CLI が URL 一覧から数える
        summary = {"url_count": len(store.list_urls(profile))}
    except asyncio.CancelledError:
        if heartbeat.lost:
            # ジョブを失ったための取り消し。スキャン結果の保存とメールをせずに、終了コード 83 で終わる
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

        # 同時実行数を設定から取得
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

                # 全てのタスクが完了するのを待つ
                if tasks:
                    await asyncio.gather(*tasks)
                logger.info("All async workers have finished.")

                # スキャン結果は、後続の処理（スクリーンショット・通知）で失敗しても失われないよう、先に保存する
                data_manager.save_data()

                # --- 差分チェック ---
                diff_urls = data_manager.chk_diff()

                # --- Screenshot Generation ---
                ss_config = config.get("screenshot", {})
                if diff_urls and ss_config.get("enabled", False):
                    perm_dir = user.image_dir_path  # Use the correct path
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

        # --- Update DataFrame with permanent image filenames ---
        if permanent_image_list:
            for i, url in enumerate(diff_urls):
                # Assuming the lists correspond by index
                if i < len(permanent_image_list):
                    image_path = permanent_image_list[i]
                    if image_path:
                        data_manager.update_image_filename(url, image_path)

        # --- データ保存 (画像ファイル名を含む) ---
        data_manager.save_data()

        # --- 通知処理 ---
        # メールを送る直前に、ジョブが running か確かめる。取り消された・時間切れのときは送らない（終了コード 83）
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
        # 一時フォルダの再クリーンアップ（途中例外時も確実に削除する）
        _cleanup_temp_dir(temp_dir)


if __name__ == "__main__":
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
        # DB のスキーマの版が古い、取り込み元ファイルが読めない、すでに実行中、ジョブを失った。
        # 見分けやすい終了コードで終わる（一覧は storage/exit_codes.py）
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
        raise SystemExit(exc.exit_code) from exc
