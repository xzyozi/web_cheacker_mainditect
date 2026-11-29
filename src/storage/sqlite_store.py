"""SQLite ベースの状態・スキャンジョブ永続化ストア（#104）。"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import tempfile
from typing import Any
from urllib.parse import urlparse
import uuid

logger = logging.getLogger(__name__)

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS urls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile TEXT NOT NULL,
    url TEXT NOT NULL,
    run_code TEXT NOT NULL DEFAULT '',
    result_vl TEXT NOT NULL DEFAULT '',
    updated_datetime TEXT NOT NULL DEFAULT '',
    full_scan_datetime TEXT NOT NULL DEFAULT '',
    css_selector_list TEXT NOT NULL DEFAULT '[]',
    web_page_type TEXT NOT NULL DEFAULT '',
    image_filename TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE(profile, url)
);

CREATE INDEX IF NOT EXISTS idx_urls_profile ON urls (profile);

CREATE TABLE IF NOT EXISTS scan_jobs (
    id TEXT PRIMARY KEY,
    profile TEXT NOT NULL,
    status TEXT NOT NULL,
    trigger_source TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL DEFAULT '',
    exit_code INTEGER,
    error_message TEXT NOT NULL DEFAULT '',
    summary_json TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_scan_jobs_profile_started
    ON scan_jobs (profile, started_at DESC);

CREATE TABLE IF NOT EXISTS relay_rooms (
    room_key TEXT PRIMARY KEY,
    state_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS relay_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    room_key TEXT NOT NULL,
    seq INTEGER NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(room_key, seq)
);
"""


class InvalidUrlError(ValueError):
    """監視対象 URL の形式が不正な場合に送出される。"""


class DuplicateUrlError(ValueError):
    """同一プロファイルに既に同じ URL が登録されている場合に送出される。"""


class ScanAlreadyRunningError(RuntimeError):
    """同一プロファイルでスキャンジョブが既に実行中の場合に送出される。"""

    def __init__(self, job_id: str) -> None:
        self.job_id = job_id
        super().__init__(f"Scan job '{job_id}' is already running for this profile.")


def atomic_write_text(target: Path, content: str, encoding: str = "utf-8") -> None:
    """一時ファイルを同一ディレクトリに作成し、原子的置換でテキストを書き込む。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding=encoding,
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(content)
        os.replace(tmp_path, target)
        tmp_path = None
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def validate_http_url(url: str) -> str:
    """http/https スキームで制御文字を含まない URL であることを検証する。"""
    if not isinstance(url, str):
        raise InvalidUrlError("URL must be a string.")
    cleaned = url.strip()
    if not cleaned or _CONTROL_CHAR_RE.search(cleaned):
        raise InvalidUrlError("URL must not be empty or contain control characters.")
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise InvalidUrlError("URL must use http or https scheme with a valid host.")
    return cleaned


def _parse_selector_list(raw_value: Any) -> list[str]:
    if isinstance(raw_value, list):
        return [str(x) for x in raw_value if isinstance(x, str)]
    if isinstance(raw_value, str):
        try:
            loaded = json.loads(raw_value)
            if isinstance(loaded, list):
                return [str(x) for x in loaded if isinstance(x, str)]
        except ValueError:
            return []
    return []


def _normalize_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "profile": row["profile"],
        "url": row["url"],
        "run_code": row["run_code"],
        "result_vl": row["result_vl"],
        "updated_datetime": row["updated_datetime"],
        "full_scan_datetime": row["full_scan_datetime"],
        "css_selector_list": _parse_selector_list(row["css_selector_list"]),
        "web_page_type": row["web_page_type"],
        "image_filename": row["image_filename"],
        "created_at": row["created_at"],
    }


def _normalize_job(row: sqlite3.Row) -> dict[str, Any]:
    try:
        summary = json.loads(row["summary_json"]) if row["summary_json"] else {}
    except ValueError:
        summary = {}
    return {
        "id": row["id"],
        "profile": row["profile"],
        "status": row["status"],
        "trigger_source": row["trigger_source"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
        "exit_code": row["exit_code"],
        "error_message": row["error_message"],
        "summary": summary if isinstance(summary, dict) else {},
    }


class SQLiteStateStore:
    """URL 状態一覧・スキャンジョブ履歴を管理する SQLite ストア。"""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA_SQL)

    def _insert_url_row(
        self,
        conn: sqlite3.Connection,
        profile: str,
        item: dict[str, Any],
        now: str,
    ) -> bool:
        raw_url = item.get("url", "")
        try:
            url = validate_http_url(raw_url)
        except InvalidUrlError:
            logger.warning(f"Skipping invalid URL in profile '{profile}': {raw_url!r}")
            return False

        selectors = _parse_selector_list(item.get("css_selector_list"))
        cursor = conn.execute(
            """
            INSERT OR IGNORE INTO urls (
                profile, url, run_code, result_vl, updated_datetime,
                full_scan_datetime, css_selector_list, web_page_type,
                image_filename, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                profile,
                url,
                str(item.get("run_code") or ""),
                str(item.get("result_vl") or ""),
                str(item.get("updated_datetime") or ""),
                str(item.get("full_scan_datetime") or ""),
                json.dumps(selectors, ensure_ascii=False),
                str(item.get("web_page_type") or ""),
                str(item.get("image_filename") or ""),
                now,
            ),
        )
        return cursor.rowcount > 0

    @staticmethod
    def _read_json_records(json_path: Path) -> list[dict[str, Any]] | None:
        if not json_path.is_file():
            return None
        try:
            raw_text = json_path.read_text(encoding="utf-8").strip()
            if not raw_text:
                return []
            loaded = json.loads(raw_text)
        except (OSError, UnicodeDecodeError, ValueError) as e:
            logger.warning(f"Could not read JSON file '{json_path}': {e}")
            return None
        if not isinstance(loaded, list):
            return None
        return [item for item in loaded if isinstance(item, dict)]

    def import_urls_from_json_if_empty(self, profile: str, json_path: str | Path) -> int:
        """対象プロファイルのレコードが DB に無い場合のみ既存 cheacker_url.json を取り込む。"""
        path = Path(json_path)
        records = self._read_json_records(path)
        if not records:
            return 0

        now = _utc_now_iso()
        inserted = 0
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                existing = conn.execute("SELECT COUNT(*) FROM urls WHERE profile = ?", (profile,)).fetchone()[0]
                if existing > 0:
                    conn.execute("COMMIT")
                    return 0
                for item in records:
                    if self._insert_url_row(conn, profile, item, now):
                        inserted += 1
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return inserted

    def sync_urls_from_json(self, profile: str, json_path: str | Path) -> list[dict[str, Any]]:
        """CLI スキャン完了後の cheacker_url.json で DB の該当プロファイル状態を同期する。"""
        records = self._read_json_records(Path(json_path))
        if records is None:
            return self.list_urls(profile)

        now = _utc_now_iso()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute("DELETE FROM urls WHERE profile = ?", (profile,))
                for item in records:
                    self._insert_url_row(conn, profile, item, now)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return self.list_urls(profile)

    def export_urls_to_json(self, profile: str, json_path: str | Path) -> None:
        """DB の該当プロファイル一覧を既存の cheacker_url.json 形式へ原子的に書き出す。"""
        target = Path(json_path)
        rows = self.list_urls(profile)
        payload = [
            {
                "url": r["url"],
                "run_code": r["run_code"],
                "result_vl": r["result_vl"],
                "updated_datetime": r["updated_datetime"],
                "full_scan_datetime": r["full_scan_datetime"],
                "css_selector_list": r["css_selector_list"],
                "web_page_type": r["web_page_type"],
                "image_filename": r["image_filename"],
            }
            for r in rows
        ]
        atomic_write_text(target, json.dumps(payload, ensure_ascii=False, indent=4))

    def list_urls(self, profile: str) -> list[dict[str, Any]]:
        """指定プロファイルの監視 URL 一覧を登録順で返す。"""
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM urls WHERE profile = ? ORDER BY id ASC", (profile,)).fetchall()
        return [_normalize_row(row) for row in rows]

    def add_url(self, profile: str, url: str) -> dict[str, Any]:
        """指定プロファイルに新しい監視 URL を追加する。"""
        valid_url = validate_http_url(url)
        now = _utc_now_iso()
        with self._connect() as conn:
            try:
                cursor = conn.execute(
                    "INSERT INTO urls (profile, url, created_at) VALUES (?, ?, ?)",
                    (profile, valid_url, now),
                )
            except sqlite3.IntegrityError as e:
                raise DuplicateUrlError(f"URL already registered for profile '{profile}': {valid_url}") from e
            row = conn.execute("SELECT * FROM urls WHERE id = ?", (cursor.lastrowid,)).fetchone()
        assert row is not None
        return _normalize_row(row)

    def delete_url(self, profile: str, url: str) -> bool:
        """指定プロファイルから指定 URL を削除する。存在した場合 True を返す。"""
        with self._connect() as conn:
            cursor = conn.execute("DELETE FROM urls WHERE profile = ? AND url = ?", (profile, url))
        return cursor.rowcount > 0

    def try_create_running_job(self, profile: str, trigger_source: str = "web") -> dict[str, Any]:
        """同一プロファイルで実行中ジョブが無いことを検査した上で新しい実行ジョブを登録する。"""
        job_id = str(uuid.uuid4())
        now = _utc_now_iso()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                active = conn.execute(
                    "SELECT id FROM scan_jobs WHERE profile = ? AND status IN ('queued', 'running') LIMIT 1",
                    (profile,),
                ).fetchone()
                if active is not None:
                    raise ScanAlreadyRunningError(str(active["id"]))

                conn.execute(
                    """
                    INSERT INTO scan_jobs (id, profile, status, trigger_source, started_at)
                    VALUES (?, ?, 'running', ?, ?)
                    """,
                    (job_id, profile, trigger_source, now),
                )
                row = conn.execute("SELECT * FROM scan_jobs WHERE id = ?", (job_id,)).fetchone()
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        assert row is not None
        return _normalize_job(row)

    def fail_interrupted_jobs(
        self,
        reason: str = "Scan job interrupted by server restart or unexpected termination.",
    ) -> int:
        """起動時リカバリとして未終了（queued / running）のジョブを failed へ更新する。"""
        now = _utc_now_iso()
        with self._connect() as conn:
            cursor = conn.execute(
                """
                UPDATE scan_jobs
                SET status = 'failed', finished_at = ?, error_message = ?
                WHERE status IN ('queued', 'running')
                """,
                (now, reason),
            )
        return cursor.rowcount

    def finish_job(
        self,
        job_id: str,
        status: str,
        exit_code: int | None = None,
        error_message: str = "",
        summary: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """実行中ジョブを終了状態へ更新する。"""
        if status not in ("succeeded", "failed"):
            raise ValueError(f"Invalid finished job status: {status}")
        now = _utc_now_iso()
        summary_json = json.dumps(summary or {}, ensure_ascii=False)
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE scan_jobs
                SET status = ?, finished_at = ?, exit_code = ?, error_message = ?, summary_json = ?
                WHERE id = ?
                """,
                (status, now, exit_code, error_message, summary_json, job_id),
            )
            row = conn.execute("SELECT * FROM scan_jobs WHERE id = ?", (job_id,)).fetchone()
        return _normalize_job(row) if row is not None else None

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        """ジョブ ID からジョブ情報を返す。"""
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM scan_jobs WHERE id = ?", (job_id,)).fetchone()
        return _normalize_job(row) if row is not None else None

    def list_jobs(self, profile: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        """実行履歴を新しい順に返す。"""
        bounded = max(1, min(limit, 100))
        with self._connect() as conn:
            if profile is not None:
                rows = conn.execute(
                    "SELECT * FROM scan_jobs WHERE profile = ? ORDER BY started_at DESC LIMIT ?",
                    (profile, bounded),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM scan_jobs ORDER BY started_at DESC LIMIT ?",
                    (bounded,),
                ).fetchall()
        return [_normalize_job(row) for row in rows]
