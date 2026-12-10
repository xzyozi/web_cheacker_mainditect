"""SQLite ベースの状態・スキャンジョブ永続化ストア（#104）。"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import closing
import copy
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import tempfile
from typing import Any, Literal
from urllib.parse import urlparse
import uuid

import yaml

from .app_config import (
    ConfigValidationError,
    allowed_sections,
    clean_imported_section,
    default_section,
    load_schema,
    section_errors,
    strip_removed_items,
    validate_profile_name,
    validate_section,
)
from .exit_codes import EXIT_JOB_LOST, EXIT_SCAN_ALREADY_RUNNING, EXIT_URL_FILE_UNREADABLE
from .migration import ensure_database

logger = logging.getLogger(__name__)

# スキャンのジョブの、生きていることを示す時刻の更新間隔と時間切れ（ADR-004 2.6）。テストで差し替えられるよう、
# モジュールの定数にし、使う側は呼び出しのたびに読む
JOB_HEARTBEAT_INTERVAL_SECONDS = 30.0
JOB_TTL_SECONDS = 180.0
_STALE_JOB_REASON = "Scan job timed out: no heartbeat from the scan process."

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")


# スキャンが書く項目。url と css_selector_list は別に扱う
_SCAN_TEXT_FIELDS = (
    "run_code",
    "result_vl",
    "updated_datetime",
    "full_scan_datetime",
    "web_page_type",
    "image_filename",
)

URL_FILE_UNREADABLE_EXIT_CODE = EXIT_URL_FILE_UNREADABLE


class UrlFileUnreadableError(RuntimeError):
    """取り込み元の ``cheacker_url.json`` が読めない場合に送出される。直すまで、そのプロファイルはスキャンできない。"""

    exit_code = URL_FILE_UNREADABLE_EXIT_CODE

    def __init__(self, path: Path, reason: str) -> None:
        self.path = path
        self.reason = reason
        super().__init__(
            f"URL の取り込み元ファイル '{path}' を読めません（{reason}）。"
            "中身を直すか、不要ならファイルを削除または名前を変えてください。直すまで、このプロファイルのスキャンはできません。"
        )


@dataclass
class UrlImportResult:
    """``import_url_file_once`` の結果。"""

    status: Literal["imported", "already_imported", "no_file"]
    inserted: int = 0
    updated: int = 0
    kept: int = 0
    skipped_invalid: int = 0
    renamed_to: Path | None = None


def _parse_run_code(value: Any) -> datetime | None:
    """run_code（ISO 8601 の保存時刻）を読む。読めない値は None（取り込みでは最も古いものとして扱う）。"""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def read_url_file_records(json_path: Path) -> tuple[list[dict[str, Any]], int]:
    """旧 ``cheacker_url.json`` を読み、(レコードの一覧, オブジェクトでない要素の数) を返す。

    空のファイルは 0 件として読む。読めない場合（読み込み・文字コード・JSON の誤り、配列でない）は
    ``UrlFileUnreadableError`` を送出する。
    """
    try:
        raw_text = json_path.read_text(encoding="utf-8").strip()
        loaded = json.loads(raw_text) if raw_text else []
    except (OSError, UnicodeDecodeError) as e:
        raise UrlFileUnreadableError(json_path, f"読み込みに失敗: {type(e).__name__}") from e
    except ValueError as e:
        raise UrlFileUnreadableError(json_path, "JSON として不正") from e
    if not isinstance(loaded, list):
        raise UrlFileUnreadableError(json_path, "JSON の配列ではない")
    records = [item for item in loaded if isinstance(item, dict)]
    return records, len(loaded) - len(records)


def _rename_imported_file(path: Path) -> Path | None:
    """取り込んだファイルの名前に ``.imported`` を付ける。すでにあれば連番を付け、失敗しても取り込みは有効とする。"""
    target = path.with_name(f"{path.name}.imported")
    counter = 1
    while target.exists():
        target = path.with_name(f"{path.name}.imported.{counter}")
        counter += 1
    try:
        os.replace(path, target)
    except OSError as e:
        logger.warning(f"Could not rename imported file '{path}': {e}")
        return None
    return target


CONFIG_FILE_UNREADABLE_EXIT_CODE = URL_FILE_UNREADABLE_EXIT_CODE

ConfigSource = Literal["profile", "common", "default"]


class ConfigFileUnreadableError(RuntimeError):
    """取り込み元のプロファイルの ``config.yaml`` が読めない場合に送出される。直すまで、スキャンできない。"""

    exit_code = CONFIG_FILE_UNREADABLE_EXIT_CODE

    def __init__(self, path: Path, reason: str) -> None:
        self.path = path
        self.reason = reason
        super().__init__(
            f"設定の取り込み元ファイル '{path}' を読めません（{reason}）。"
            "中身を直すか、不要ならファイルを削除または名前を変えてください。直すまで、このプロファイルのスキャンはできません。"
        )


@dataclass(frozen=True)
class ConfigSection:
    """解決した1つの節。``revision`` はプロファイルの行の版番号（行が無ければ None）。"""

    value: dict[str, Any]
    source: ConfigSource
    revision: int | None

    def to_dict(self) -> dict[str, Any]:
        return {"value": copy.deepcopy(self.value), "source": self.source, "revision": self.revision}


@dataclass(frozen=True)
class ProfileConfig:
    """節ごとに解決したプロファイルの設定。"""

    sections: dict[str, ConfigSection]

    @property
    def config(self) -> dict[str, dict[str, Any]]:
        """節 → 項目の辞書。どこにも書かれていない節（出どころ ``default``）は含めない（使う側が既定値を使う）。"""
        return {name: copy.deepcopy(s.value) for name, s in self.sections.items() if s.source != "default"}

    @property
    def source(self) -> ConfigSource:
        """全体の出どころ。どれかの節がプロファイルの値なら ``profile``、共通の設定の節があれば ``common``。"""
        sources = {s.source for s in self.sections.values()}
        if "profile" in sources:
            return "profile"
        return "common" if "common" in sources else "default"

    def section_states(self) -> dict[str, dict[str, Any]]:
        return {name: {"source": s.source, "revision": s.revision} for name, s in self.sections.items()}


@dataclass(frozen=True)
class ConfigSectionChange:
    """保存する1つの節。``revision`` は期待する版番号（行が無ければ None）、``value`` の None は共通の設定に戻す。"""

    revision: int | None
    value: dict[str, Any] | None


class ConfigRevisionConflictError(RuntimeError):
    """保存する節の版番号が1つでも違う場合に送出される。何も保存していない。``conflicts`` は衝突した節の今の状態。"""

    def __init__(self, conflicts: dict[str, ConfigSection]) -> None:
        self.conflicts = conflicts
        super().__init__(f"Config revision conflict: {sorted(conflicts)}")


@dataclass
class ConfigImportResult:
    """``import_config_file_once`` の結果。節の名前を、ファイルから・既定値で作った・DB の行を残した、に分ける。"""

    status: Literal["imported", "already_imported", "no_file"]
    from_file: list[str] = field(default_factory=list)
    defaulted: list[str] = field(default_factory=list)
    kept_existing: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    renamed_to: Path | None = None


@dataclass(frozen=True)
class ProfileDataSummary:
    """プロファイルの DB のデータの件数（管理用 CLI の確認と結果の表示に使う）。

    ``config_sections`` は、値を持つ節の行の数（値が NULL の行は数えない）。
    """

    urls: int
    jobs: int
    config_sections: int


@dataclass(frozen=True)
class ProfileReplaceResult:
    """``replace_profile_data`` の結果。``None`` で渡さなかった種類の件数は 0。"""

    urls_deleted: int = 0
    urls_inserted: int = 0
    urls_skipped: int = 0
    config_sections_written: int = 0


def read_config_file(path: Path) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """プロファイルの ``config.yaml`` を読み、(取り込む節, 警告の一覧) を返す。

    空のファイル（空・null）は節なしとして読む。許可していない節、廃止した項目、知らない項目は捨てて警告にする。
    範囲・選択肢に合わない値は警告だけで残す。null の節は項目のない節として読む。
    読めない場合（読み込み・文字コード・YAML の誤り、最上位が辞書でない、許可する節が辞書でない）は
    ``ConfigFileUnreadableError`` を送出する。
    """
    try:
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as e:
        raise ConfigFileUnreadableError(path, f"読み込みに失敗: {type(e).__name__}") from e
    except yaml.YAMLError as e:
        raise ConfigFileUnreadableError(path, "YAML として不正") from e
    if loaded is None:
        return {}, []
    if not isinstance(loaded, dict):
        raise ConfigFileUnreadableError(path, "最上位が辞書ではない")
    allowed = allowed_sections()
    sections: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []
    for name, value in loaded.items():
        if name not in allowed:
            warnings.append(f"節 {name} は許可していないため、取り込みません。")
            continue
        if value is None:
            value = {}
        if not isinstance(value, dict):
            raise ConfigFileUnreadableError(path, f"節 {name} が辞書ではない")
        cleaned, section_warnings = clean_imported_section(name, value)
        sections[name] = cleaned
        warnings.extend(section_warnings)
    return sections, warnings


def _read_common_config(path: Path) -> dict[str, dict[str, Any]]:
    """共通の設定（``users/config.yaml``）を毎回読む。無い・読めないときは空（読めないときは警告）。"""
    if not path.is_file():
        return {}
    try:
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as e:
        logger.warning(f"Could not read common config '{path}'; using no common sections: {type(e).__name__}")
        return {}
    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        logger.warning(f"Common config '{path}' is not a mapping; using no common sections.")
        return {}
    common: dict[str, dict[str, Any]] = {}
    for name in allowed_sections():
        value = loaded.get(name)
        if isinstance(value, dict):
            common[name] = value
        elif value is not None:
            logger.warning(f"Section '{name}' in common config '{path}' is not a mapping; ignoring it.")
    return common


def _decode_section(profile: str, section: str, raw: str) -> dict[str, Any]:
    try:
        value = json.loads(raw)
    except ValueError:
        value = None
    if not isinstance(value, dict):
        logger.warning(f"Stored config section '{section}' of profile '{profile}' is not an object; using empty.")
        return {}
    return value


def _resolve_config(
    profile: str, rows: dict[str, tuple[str | None, int]], common: dict[str, dict[str, Any]]
) -> ProfileConfig:
    sections: dict[str, ConfigSection] = {}
    for name in allowed_sections():
        row = rows.get(name)
        revision = row[1] if row is not None else None
        if row is not None and row[0] is not None:
            sections[name] = ConfigSection(_decode_section(profile, name, row[0]), "profile", revision)
        elif name in common:
            sections[name] = ConfigSection(copy.deepcopy(common[name]), "common", revision)
        else:
            sections[name] = ConfigSection({}, "default", revision)
    return ProfileConfig(sections)


class InvalidUrlError(ValueError):
    """監視対象 URL の形式が不正な場合に送出される。"""


class DuplicateUrlError(ValueError):
    """同一プロファイルに既に同じ URL が登録されている場合に送出される。"""


class ScanAlreadyRunningError(RuntimeError):
    """同一プロファイルでスキャンジョブが既に実行中の場合に送出される。"""

    exit_code = EXIT_SCAN_ALREADY_RUNNING

    def __init__(self, job_id: str) -> None:
        self.job_id = job_id
        super().__init__(f"Scan job '{job_id}' is already running for this profile.")


class JobNotOwnedError(RuntimeError):
    """``adopt_job`` で、ジョブが存在しない・プロファイルが違う・``running`` でない場合に送出される。"""

    exit_code = EXIT_JOB_LOST

    def __init__(self, job_id: str, reason: str) -> None:
        self.job_id = job_id
        self.reason = reason
        super().__init__(f"Scan job '{job_id}' cannot be adopted: {reason}.")


class JobLostError(RuntimeError):
    """持っているはずのジョブが ``running`` でなくなっていた場合に送出される（取り消された、時間切れ）。"""

    exit_code = EXIT_JOB_LOST

    def __init__(self, job_id: str) -> None:
        self.job_id = job_id
        super().__init__(f"Scan job '{job_id}' is no longer running.")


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


def _iso_z(moment: datetime) -> str:
    """ジョブの時刻の書式。マイクロ秒を常に付け、文字列の比較が時刻の順になるようにする（時間切れの判定に使う）。"""
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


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
        "heartbeat_at": row["heartbeat_at"],
        "finished_at": row["finished_at"],
        "exit_code": row["exit_code"],
        "error_message": row["error_message"],
        "summary": summary if isinstance(summary, dict) else {},
    }


def _require_non_empty_str(value: Any, field: str, *, forbid_nul: bool = False) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{field} must be a non-empty string.")
    if forbid_nul and "\x00" in value:
        raise ValueError(f"{field} must not contain NUL bytes.")
    return value


def _require_int(value: Any, field: str, *, min_value: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field} must be an integer.")
    if min_value is not None and value < min_value:
        raise ValueError(f"{field} must be >= {min_value}.")
    return value


def _require_optional_int(value: Any, field: str) -> int | None:
    if value is None:
        return None
    return _require_int(value, field)


def _require_optional_str(value: Any, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string or null.")
    return value


def _normalize_relay_room_key(tenant_id: str | None, room_id: str) -> tuple[str | None, str, str]:
    clean_room = _require_non_empty_str(room_id, "roomId", forbid_nul=True)
    if tenant_id is None or tenant_id == "":
        clean_tenant: str | None = None
    else:
        clean_tenant = _require_non_empty_str(tenant_id, "tenantId", forbid_nul=True)
    return clean_tenant, clean_room, f"{clean_tenant or ''}\u0000{clean_room}"


def _extract_room_key(room: Any) -> tuple[str | None, str, str]:
    if not isinstance(room, dict):
        raise ValueError("room must be an object.")
    tenant_raw = room.get("tenantId")
    if tenant_raw is not None and not isinstance(tenant_raw, str):
        raise ValueError("tenantId must be a string or null.")
    return _normalize_relay_room_key(tenant_raw, room.get("roomId", ""))


def _validate_control_state(control: Any) -> dict[str, Any]:
    if not isinstance(control, dict):
        raise ValueError("nextControl must be an object.")
    send_filter = control.get("sendFilter")
    if not isinstance(send_filter, dict) or send_filter.get("mode") not in ("ALL", "NONE", "TYPES"):
        raise ValueError("nextControl.sendFilter is invalid.")
    holder_id = _require_optional_str(control.get("holderId"), "nextControl.holderId")
    normalized_filter: dict[str, Any] = {"mode": send_filter["mode"]}
    for list_key in ("types", "targetIds"):
        if list_key in send_filter and send_filter[list_key] is not None:
            raw_list = send_filter[list_key]
            if not isinstance(raw_list, list) or not all(isinstance(x, str) for x in raw_list):
                raise ValueError(f"nextControl.sendFilter.{list_key} must be an array of strings.")
            normalized_filter[list_key] = list(raw_list)
    return {"sendFilter": normalized_filter, "holderId": holder_id}


def _persisted_room_state(state: dict[str, Any]) -> dict[str, Any]:
    return {
        "controlSeq": state["controlSeq"],
        "control": state["control"],
        "leaseExpiresAt": state["leaseExpiresAt"],
        "eventSeq": state["eventSeq"],
    }


def _room_key_dict(room_key: str, state: dict[str, Any]) -> dict[str, Any]:
    room_id = state.get("roomId")
    tenant_id = state.get("tenantId")
    if not isinstance(room_id, str) or not room_id:
        raw_tenant, raw_room = room_key.split("\x00", 1)
        tenant_id = raw_tenant or None
        room_id = raw_room
    result: dict[str, Any] = {"roomId": room_id}
    if isinstance(tenant_id, str) and tenant_id:
        result["tenantId"] = tenant_id
    return result


class SQLiteStateStore:
    """URL 状態一覧・スキャンジョブ履歴を管理する SQLite ストア。"""

    def __init__(self, db_path: str | Path, *, clock: Callable[[], datetime] | None = None) -> None:
        """``clock`` はジョブの時刻に使う現在時刻（UTC）。テストで固定の時刻を入れるために差し替える。"""
        self._clock: Callable[[], datetime] = clock if clock is not None else lambda: datetime.now(timezone.utc)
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
        # 表を作る前にスキーマの版を確認する。古い DB・互換でない DB は例外で止まる（ADR-005）
        with closing(self._connect()) as conn:
            ensure_database(conn, self.db_path)

    @staticmethod
    def _is_imported(conn: sqlite3.Connection, profile: str) -> bool:
        return conn.execute("SELECT 1 FROM url_imports WHERE profile = ?", (profile,)).fetchone() is not None

    def _merge_url_records(
        self,
        conn: sqlite3.Connection,
        profile: str,
        records: list[dict[str, Any]],
        now: str,
    ) -> UrlImportResult:
        """取り込む行を DB へ合流させる。DB にない URL は足し、同じ URL は run_code が新しい側の内容を残す。"""
        result = UrlImportResult(status="imported")
        existing: dict[str, datetime | None] = {
            row["url"]: _parse_run_code(row["run_code"])
            for row in conn.execute("SELECT url, run_code FROM urls WHERE profile = ?", (profile,))
        }
        for item in records:
            try:
                url = validate_http_url(item.get("url", ""))
            except InvalidUrlError:
                logger.warning(f"Skipping invalid URL in profile '{profile}': {item.get('url')!r}")
                result.skipped_invalid += 1
                continue

            if url not in existing:
                if self._insert_url_row(conn, profile, item, now):
                    existing[url] = _parse_run_code(item.get("run_code"))
                    result.inserted += 1
                continue

            file_run = _parse_run_code(item.get("run_code"))
            db_run = existing[url]
            if file_run is not None and (db_run is None or file_run > db_run):
                conn.execute(
                    """
                    UPDATE urls
                    SET run_code = ?, result_vl = ?, updated_datetime = ?, full_scan_datetime = ?,
                        css_selector_list = ?, web_page_type = ?, image_filename = ?
                    WHERE profile = ? AND url = ?
                    """,
                    (
                        str(item.get("run_code") or ""),
                        str(item.get("result_vl") or ""),
                        str(item.get("updated_datetime") or ""),
                        str(item.get("full_scan_datetime") or ""),
                        json.dumps(_parse_selector_list(item.get("css_selector_list")), ensure_ascii=False),
                        str(item.get("web_page_type") or ""),
                        str(item.get("image_filename") or ""),
                        profile,
                        url,
                    ),
                )
                existing[url] = file_run
                result.updated += 1
            else:
                result.kept += 1
        return result

    def import_url_file_once(self, profile: str, json_path: str | Path) -> UrlImportResult:
        """旧 ``cheacker_url.json`` を、プロファイルごとに一度だけ DB へ取り込む（ADR-004 2.4）。

        取り込んだ記録を ``url_imports`` に残し、以後はファイルを読まない。取り込んだファイルは、運用者に知らせるため
        名前に ``.imported`` を付ける。読めないファイルは取り込まず ``UrlFileUnreadableError`` を送出する。
        """
        path = Path(json_path)
        with closing(self._connect()) as conn:
            if self._is_imported(conn, profile):
                return UrlImportResult(status="already_imported")
            if not path.is_file():
                return UrlImportResult(status="no_file")
            records, skipped_non_object = read_url_file_records(path)

            conn.execute("BEGIN IMMEDIATE")
            try:
                if self._is_imported(conn, profile):
                    conn.execute("COMMIT")
                    return UrlImportResult(status="already_imported")
                result = self._merge_url_records(conn, profile, records, _utc_now_iso())
                result.skipped_invalid += skipped_non_object
                conn.execute(
                    "INSERT INTO url_imports (profile, imported_at, source_name, url_count) VALUES (?, ?, ?, ?)",
                    (profile, _utc_now_iso(), path.name, len(records)),
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        result.renamed_to = _rename_imported_file(path)
        return result

    # ------------------------------------------------------------------
    # プロファイルの設定（ADR-004 2.4、#117 D-3）
    # ------------------------------------------------------------------

    @staticmethod
    def _is_config_imported(conn: sqlite3.Connection, profile: str) -> bool:
        return conn.execute("SELECT 1 FROM config_imports WHERE profile = ?", (profile,)).fetchone() is not None

    @staticmethod
    def _read_config_rows(conn: sqlite3.Connection, profile: str) -> dict[str, tuple[str | None, int]]:
        return {
            row["section"]: (row["value_json"], int(row["revision"]))
            for row in conn.execute(
                "SELECT section, value_json, revision FROM profile_config WHERE profile = ?", (profile,)
            )
        }

    @staticmethod
    def _next_revision(conn: sqlite3.Connection) -> int:
        """DB 全体で1つの通し番号を1つ進めて返す。呼び出し側の ``BEGIN IMMEDIATE`` の中で使う。"""
        if conn.execute("UPDATE revision_sequence SET value = value + 1 WHERE id = 1").rowcount == 0:
            conn.execute("INSERT INTO revision_sequence (id, value) VALUES (1, 1)")
        row = conn.execute("SELECT value FROM revision_sequence WHERE id = 1").fetchone()
        return int(row["value"])

    def _write_config_section(
        self,
        conn: sqlite3.Connection,
        profile: str,
        section: str,
        value: dict[str, Any] | None,
        now: str,
    ) -> int:
        """節の行を書き、新しい版番号を返す。``value`` が None なら行を消さずに値を NULL にする。"""
        revision = self._next_revision(conn)
        value_json = None if value is None else json.dumps(value, ensure_ascii=False, sort_keys=True)
        conn.execute(
            """
            INSERT INTO profile_config (profile, section, value_json, revision, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (profile, section) DO UPDATE SET
                value_json = excluded.value_json, revision = excluded.revision, updated_at = excluded.updated_at
            """,
            (profile, section, value_json, revision, now),
        )
        return revision

    def get_profile_config(self, profile: str, common_config_path: str | Path) -> ProfileConfig:
        """節ごとに設定を解決する。プロファイルの行の値（NULL でなければ）、共通の設定の節、空、の順に選ぶ。"""
        validate_profile_name(profile)
        common = _read_common_config(Path(common_config_path))
        with closing(self._connect()) as conn:
            rows = self._read_config_rows(conn, profile)
        return _resolve_config(profile, rows, common)

    def save_profile_config(
        self,
        profile: str,
        changes: Mapping[str, ConfigSectionChange],
        common_config_path: str | Path,
    ) -> ProfileConfig:
        """変えた節だけを、節ごとの版番号を確かめて保存する（PATCH）。

        1つの ``BEGIN IMMEDIATE`` の中で全節の版番号を確かめ、1つでも違えば何も書かずに
        ``ConfigRevisionConflictError`` を送出する。値は一元定義で検査し、不合格なら ``ConfigValidationError``。
        成功したら、節ごとに通し番号から新しい版番号を振り、保存後の設定を返す。
        """
        validate_profile_name(profile)
        if not changes:
            raise ConfigValidationError(["At least one section is required."])
        allowed = allowed_sections()
        errors: list[str] = []
        normalized: dict[str, ConfigSectionChange] = {}
        for section, change in changes.items():
            if section not in allowed:
                errors.append(f"{section} is not an allowed section.")
                continue
            revision = change.revision
            if revision is not None and (isinstance(revision, bool) or not isinstance(revision, int)):
                errors.append(f"{section}.revision must be an integer or null.")
                continue
            try:
                value = None if change.value is None else validate_section(section, change.value)
            except ConfigValidationError as exc:
                errors.extend(exc.errors)
                continue
            normalized[section] = ConfigSectionChange(revision, value)
        if errors:
            raise ConfigValidationError(errors)

        common = _read_common_config(Path(common_config_path))
        now = _utc_now_iso()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                rows = self._read_config_rows(conn, profile)
                conflicts = [
                    section
                    for section, change in normalized.items()
                    if (rows[section][1] if section in rows else None) != change.revision
                ]
                if conflicts:
                    current = _resolve_config(profile, rows, common)
                    conn.execute("ROLLBACK")
                    raise ConfigRevisionConflictError({s: current.sections[s] for s in conflicts})
                for section, change in normalized.items():
                    self._write_config_section(conn, profile, section, change.value, now)
                rows = self._read_config_rows(conn, profile)
                conn.execute("COMMIT")
            except ConfigRevisionConflictError:
                raise
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return _resolve_config(profile, rows, common)

    def replace_changed_sections(
        self,
        profile: str,
        config: Mapping[str, Any],
        common_config_path: str | Path,
    ) -> ProfileConfig:
        """互換の PUT: 送られた各節を今効いている値と比べ、違う節だけを版番号を確かめずに書く。

        廃止した項目（``screenshot.temporary_dir`` など、古い画面が送る）は比べる前に取り除く。
        次の画面側の変更で PUT を削除したら、このメソッドも削除する（非推奨）。
        """
        validate_profile_name(profile)
        allowed = allowed_sections()
        errors: list[str] = []
        values: dict[str, dict[str, Any]] = {}
        for section, raw_value in config.items():
            if section not in allowed:
                errors.append(f"{section} is not an allowed section.")
                continue
            if not isinstance(raw_value, dict):
                errors.append(f"{section} must be an object.")
                continue
            try:
                values[section] = validate_section(section, strip_removed_items(section, raw_value))
            except ConfigValidationError as exc:
                errors.extend(exc.errors)
        if errors:
            raise ConfigValidationError(errors)

        common = _read_common_config(Path(common_config_path))
        now = _utc_now_iso()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                rows = self._read_config_rows(conn, profile)
                current = _resolve_config(profile, rows, common)
                for section, value in values.items():
                    if current.sections[section].value != value:
                        self._write_config_section(conn, profile, section, value, now)
                rows = self._read_config_rows(conn, profile)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return _resolve_config(profile, rows, common)

    def import_config_file_once(self, profile: str, yaml_path: str | Path) -> ConfigImportResult:
        """プロファイルの ``config.yaml`` を、プロファイルごとに一度だけ DB へ取り込む（ADR-004 2.4）。

        取り込んでも効いている値を変えないよう、ファイルにない節も WCM-DS-001 の既定値で行を作る（空のファイルは
        すべての節を既定値で作る）。すでに DB に行がある節は、その行を残す。取り込んだ記録を ``config_imports`` に
        同じトランザクションで残し、ファイルの名前に ``.imported`` を付ける。読めないファイルは取り込まず
        ``ConfigFileUnreadableError`` を送出する。取り込み済みのプロファイルに残ったファイルは、読まずに警告する。
        """
        validate_profile_name(profile)
        path = Path(yaml_path)
        with closing(self._connect()) as conn:
            if self._is_config_imported(conn, profile):
                if path.is_file():
                    logger.warning(
                        f"Profile '{profile}' config was already imported; '{path.name}' is not read. "
                        "The settings are kept in the database (rename or remove the file)."
                    )
                return ConfigImportResult(status="already_imported")
            if not path.is_file():
                return ConfigImportResult(status="no_file")
            try:
                sections, warnings = read_config_file(path)
            except ConfigFileUnreadableError:
                # 同時に取り込んだ別の呼び出しが、読む直前に名前を変えた場合は、取り込み済みとして扱う
                if self._is_config_imported(conn, profile):
                    return ConfigImportResult(status="already_imported")
                raise

            result = ConfigImportResult(status="imported", warnings=warnings)
            now = _utc_now_iso()
            conn.execute("BEGIN IMMEDIATE")
            try:
                if self._is_config_imported(conn, profile):
                    conn.execute("COMMIT")
                    return ConfigImportResult(status="already_imported")
                rows = self._read_config_rows(conn, profile)
                for section in allowed_sections():
                    if section in rows:
                        result.kept_existing.append(section)
                        continue
                    if section in sections:
                        value = sections[section]
                        result.from_file.append(section)
                    else:
                        value = default_section(section)
                        result.defaulted.append(section)
                    self._write_config_section(conn, profile, section, value, now)
                conn.execute(
                    "INSERT INTO config_imports (profile, imported_at, source_name, section_count) VALUES (?, ?, ?, ?)",
                    (profile, now, path.name, len(sections)),
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        for message in warnings:
            logger.warning(f"Config import for profile '{profile}': {message}")
        if result.kept_existing:
            logger.warning(
                f"Config import for profile '{profile}': sections already in the database were kept: "
                f"{result.kept_existing}"
            )
        result.renamed_to = _rename_imported_file(path)
        return result

    # ------------------------------------------------------------------
    # 管理用 CLI の操作（ADR-004 2.4、#117 D-7）
    # ------------------------------------------------------------------

    def _require_no_active_job(self, conn: sqlite3.Connection, profile: str) -> None:
        """呼び出し側の ``BEGIN IMMEDIATE`` の中で、プロファイルの未終了のジョブがないことを確かめる。

        先にこのプロファイルの時間切れのジョブを ``failed`` にするため、止まったジョブは断る理由にならない。
        """
        self._fail_stale_in_transaction(conn, JOB_TTL_SECONDS, _STALE_JOB_REASON, profile=profile)
        active = conn.execute(
            "SELECT id FROM scan_jobs WHERE profile = ? AND status IN ('queued', 'running') LIMIT 1", (profile,)
        ).fetchone()
        if active is not None:
            raise ScanAlreadyRunningError(str(active["id"]))

    @staticmethod
    def _count_profile_data(conn: sqlite3.Connection, profile: str) -> ProfileDataSummary:
        def _count(sql: str) -> int:
            return int(conn.execute(sql, (profile,)).fetchone()[0])

        return ProfileDataSummary(
            urls=_count("SELECT COUNT(*) FROM urls WHERE profile = ?"),
            jobs=_count("SELECT COUNT(*) FROM scan_jobs WHERE profile = ?"),
            config_sections=_count("SELECT COUNT(*) FROM profile_config WHERE profile = ? AND value_json IS NOT NULL"),
        )

    def count_profile_data(self, profile: str) -> ProfileDataSummary:
        """プロファイルの URL、ジョブ履歴、値を持つ設定の節の件数を返す。"""
        validate_profile_name(profile)
        with closing(self._connect()) as conn:
            return self._count_profile_data(conn, profile)

    def delete_profile_data(
        self, profile: str, *, before_write: Callable[[], None] | None = None
    ) -> ProfileDataSummary:
        """プロファイルの DB のデータを、1つの ``BEGIN IMMEDIATE`` の中で削除し、削除した件数を返す。

        消すのは、``urls`` の行と ``scan_jobs`` の行（履歴）。設定の節の行は消さず、値を NULL にして、
        節ごとに通し番号から新しい版番号を振る（版番号を巻き戻さない。共通の設定に戻る）。
        取り込みの記録（``url_imports``、``config_imports``）は残す。
        未終了のジョブがあれば何も変えずに ``ScanAlreadyRunningError``。``before_write`` は、ロックを取り、
        ジョブを確かめたあと、書く前に呼ぶ（バックアップ用。例外なら何も変えない）。
        """
        validate_profile_name(profile)
        now = _utc_now_iso()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._require_no_active_job(conn, profile)
                if before_write is not None:
                    before_write()
                deleted = self._count_profile_data(conn, profile)
                conn.execute("DELETE FROM urls WHERE profile = ?", (profile,))
                conn.execute("DELETE FROM scan_jobs WHERE profile = ?", (profile,))
                for section, (value_json, _revision) in self._read_config_rows(conn, profile).items():
                    if value_json is not None:
                        self._write_config_section(conn, profile, section, None, now)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return deleted

    def replace_profile_data(
        self,
        profile: str,
        *,
        url_records: list[dict[str, Any]] | None = None,
        url_source_name: str = "cheacker_url.json",
        config_sections: Mapping[str, dict[str, Any]] | None = None,
        config_source_name: str = "config.yaml",
        before_write: Callable[[], None] | None = None,
    ) -> ProfileReplaceResult:
        """ファイルの内容で、プロファイルの DB のデータを置き換える（前の版から戻ってきたときの取り込み直し）。

        ``url_records`` を渡したときは、そのプロファイルの ``urls`` を消して入れ直す（不正な URL・重複は読み飛ばす）。
        ``config_sections`` を渡したときは、すべての許可する節の行を書く（ファイルにない節は WCM-DS-001 の既定値。
        ``import_config_file_once`` と同じく、効いている値を変えない）。節ごとに通し番号から新しい版番号を振る。
        渡した種類の取り込みの記録（``url_imports`` / ``config_imports``）は上書きする。
        1つの ``BEGIN IMMEDIATE`` の中で行い、未終了のジョブがあれば何も変えずに ``ScanAlreadyRunningError``。
        ``before_write`` は書く前に呼ぶ（バックアップ用）。
        """
        validate_profile_name(profile)
        if url_records is None and config_sections is None:
            raise ValueError("url_records or config_sections is required.")
        now = _utc_now_iso()
        urls_deleted = urls_inserted = urls_skipped = written = 0
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._require_no_active_job(conn, profile)
                if before_write is not None:
                    before_write()
                if url_records is not None:
                    urls_deleted = conn.execute("DELETE FROM urls WHERE profile = ?", (profile,)).rowcount
                    for item in url_records:
                        if self._insert_url_row(conn, profile, item, now):
                            urls_inserted += 1
                        else:
                            urls_skipped += 1
                    conn.execute(
                        "INSERT OR REPLACE INTO url_imports (profile, imported_at, source_name, url_count) "
                        "VALUES (?, ?, ?, ?)",
                        (profile, now, url_source_name, len(url_records)),
                    )
                if config_sections is not None:
                    for section in allowed_sections():
                        value = config_sections.get(section)
                        self._write_config_section(
                            conn, profile, section, value if value is not None else default_section(section), now
                        )
                        written += 1
                    conn.execute(
                        "INSERT OR REPLACE INTO config_imports (profile, imported_at, source_name, section_count) "
                        "VALUES (?, ?, ?, ?)",
                        (profile, now, config_source_name, len(config_sections)),
                    )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return ProfileReplaceResult(urls_deleted, urls_inserted, urls_skipped, written)

    def update_config_items(
        self,
        profile: str,
        updates: Mapping[str, Mapping[str, Any]],
        common_config_path: str | Path,
    ) -> ProfileConfig:
        """項目を指定して設定を更新する（管理用 CLI の ``config set``）。

        ``updates`` は ``{節: {項目: 値}}``。指定した項目だけを一元定義で検査する
        （不合格なら ``ConfigValidationError``）。
        1つの ``BEGIN IMMEDIATE`` の中で、今効いている節の値（既定値で補う）に重ねて、変えた節の行を書く。
        節ごとに通し番号から新しい版番号を振る。版番号の衝突は起きない（読み取りと書き込みが同じトランザクション）。
        """
        validate_profile_name(profile)
        if not updates:
            raise ConfigValidationError(["At least one item is required."])
        errors: list[str] = []
        for section, items in updates.items():
            if not items:
                errors.append(f"{section} must have at least one item.")
            errors.extend(section_errors(section, dict(items)))
        if errors:
            raise ConfigValidationError(errors)

        common = _read_common_config(Path(common_config_path))
        now = _utc_now_iso()
        schema = load_schema()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                rows = self._read_config_rows(conn, profile)
                current = _resolve_config(profile, rows, common)
                for section, items in updates.items():
                    merged = default_section(section)
                    merged.update({k: v for k, v in current.sections[section].value.items() if k in schema[section]})
                    merged.update(items)
                    self._write_config_section(conn, profile, section, merged, now)
                rows = self._read_config_rows(conn, profile)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return _resolve_config(profile, rows, common)

    def reset_config_sections(
        self,
        profile: str,
        sections: list[str] | None,
        common_config_path: str | Path,
    ) -> tuple[list[str], ProfileConfig]:
        """節を共通の設定の既定へ戻す（管理用 CLI の ``config reset``）。戻した節と、保存後の設定を返す。

        ``sections`` が None なら、すべての許可する節。値を持つ行だけを、行を消さずに値 NULL にして、新しい版番号を振る
        （もともと共通の設定を使っている節は変えない）。許可していない節は ``ConfigValidationError``。
        """
        validate_profile_name(profile)
        allowed = allowed_sections()
        targets = list(allowed) if sections is None else sections
        unknown = [s for s in targets if s not in allowed]
        if unknown:
            raise ConfigValidationError([f"{s} is not an allowed section." for s in unknown])

        common = _read_common_config(Path(common_config_path))
        now = _utc_now_iso()
        reset: list[str] = []
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                rows = self._read_config_rows(conn, profile)
                for section in targets:
                    if section in rows and rows[section][0] is not None:
                        self._write_config_section(conn, profile, section, None, now)
                        reset.append(section)
                rows = self._read_config_rows(conn, profile)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return reset, _resolve_config(profile, rows, common)

    def update_scan_results(self, profile: str, updates: list[dict[str, Any]], job_id: str | None = None) -> int:
        """スキャン結果の項目だけを、URL の行（id）ごとに更新する。更新した行数を返す。

        行ごとの更新なので、スキャン中に追加された URL は残り、削除された URL は戻らない（#115）。
        すでに削除された行は更新しない。``url`` を含む場合は、リダイレクトや最新ページ追従による URL の変更を反映する。

        ``job_id`` を渡したときは、同じ ``BEGIN IMMEDIATE`` の中で、
        そのジョブが ``running`` であることを確かめてから書く。
        ``running`` でなければ（取り消された、時間切れで failed にされた）何も書かず ``JobLostError`` を送出する。
        更新が空でも確かめる（ジョブを失ったことを呼び出し側に伝えるため）。
        """
        if not updates and job_id is None:
            return 0
        changed = 0
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                if job_id is not None:
                    running = conn.execute(
                        "SELECT 1 FROM scan_jobs WHERE id = ? AND status = 'running'", (job_id,)
                    ).fetchone()
                    if running is None:
                        raise JobLostError(job_id)
                for update in updates:
                    changed += self._update_scan_row(conn, profile, update)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return changed

    @staticmethod
    def _update_scan_row(conn: sqlite3.Connection, profile: str, update: dict[str, Any]) -> int:
        fields: dict[str, Any] = {key: str(update[key] or "") for key in _SCAN_TEXT_FIELDS if key in update}
        if "css_selector_list" in update:
            fields["css_selector_list"] = json.dumps(
                _parse_selector_list(update["css_selector_list"]), ensure_ascii=False
            )
        new_url: str | None = None
        if "url" in update:
            try:
                new_url = validate_http_url(update["url"])
            except InvalidUrlError:
                logger.warning(f"Ignoring invalid URL change for profile '{profile}': {update['url']!r}")
        if not fields and new_url is None:
            return 0

        def _run(with_url: bool) -> int:
            assignments = dict(fields)
            if with_url and new_url is not None:
                assignments["url"] = new_url
            columns = ", ".join(f"{name} = ?" for name in assignments)
            params = [*assignments.values(), int(update["id"]), profile]
            return conn.execute(f"UPDATE urls SET {columns} WHERE id = ? AND profile = ?", params).rowcount

        try:
            return _run(with_url=True)
        except sqlite3.IntegrityError:
            # 変更先の URL がすでに別の行にある。URL の変更だけをやめ、スキャン結果は残す
            logger.warning(f"URL change skipped because it is already registered: {new_url!r} (profile '{profile}')")
            return _run(with_url=False) if fields else 0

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

    # ------------------------------------------------------------------
    # スキャンのジョブの持ち主（ADR-004 2.6、#117 D-5）
    # ------------------------------------------------------------------

    def _now(self) -> datetime:
        return self._clock()

    def _fail_stale_in_transaction(
        self,
        conn: sqlite3.Connection,
        ttl_seconds: float,
        reason: str,
        profile: str | None = None,
    ) -> int:
        """時間切れの未終了のジョブを、条件付きの UPDATE で failed にする。呼び出し側のトランザクションの中で使う。

        時間切れは「COALESCE(heartbeat_at, started_at) が TTL より古い」で、同じ UPDATE の WHERE で確かめる。
        確かめと更新のあいだに生きていることを示す時刻が更新されたジョブは、対象にならない。
        """
        now = self._now()
        cutoff = _iso_z(now - timedelta(seconds=ttl_seconds))
        sql = (
            "UPDATE scan_jobs SET status = 'failed', finished_at = ?, error_message = ? "
            "WHERE status IN ('queued', 'running') AND COALESCE(heartbeat_at, started_at) < ?"
        )
        params: list[Any] = [_iso_z(now), reason, cutoff]
        if profile is not None:
            sql += " AND profile = ?"
            params.append(profile)
        return conn.execute(sql, params).rowcount

    def try_create_running_job(self, profile: str, trigger_source: str = "web") -> dict[str, Any]:
        """同一プロファイルで実行中ジョブが無いことを検査した上で新しい実行ジョブを登録する。

        同じ ``BEGIN IMMEDIATE`` の中で、まずこのプロファイルの時間切れのジョブを failed にし、
        そのあとで未終了のジョブの有無を確かめる。登録する行には ``heartbeat_at`` を現在時刻で入れる。
        ``trigger_source`` は ``web`` か ``cli``。
        """
        job_id = str(uuid.uuid4())
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._fail_stale_in_transaction(conn, JOB_TTL_SECONDS, _STALE_JOB_REASON, profile=profile)
                active = conn.execute(
                    "SELECT id FROM scan_jobs WHERE profile = ? AND status IN ('queued', 'running') LIMIT 1",
                    (profile,),
                ).fetchone()
                if active is not None:
                    raise ScanAlreadyRunningError(str(active["id"]))

                now = _iso_z(self._now())
                conn.execute(
                    """
                    INSERT INTO scan_jobs (id, profile, status, trigger_source, started_at, heartbeat_at)
                    VALUES (?, ?, 'running', ?, ?, ?)
                    """,
                    (job_id, profile, trigger_source, now, now),
                )
                row = conn.execute("SELECT * FROM scan_jobs WHERE id = ?", (job_id,)).fetchone()
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        assert row is not None
        return _normalize_job(row)

    def adopt_job(self, job_id: str, profile: str) -> dict[str, Any]:
        """正本サーバーが登録したジョブを、スキャンの CLI が引き継ぐ。

        ジョブが存在し、プロファイルが一致し、``running`` のときだけ ``heartbeat_at`` を更新して成功する。
        それ以外は ``JobNotOwnedError``。
        """
        with closing(self._connect()) as conn:
            updated = conn.execute(
                "UPDATE scan_jobs SET heartbeat_at = ? WHERE id = ? AND profile = ? AND status = 'running'",
                (_iso_z(self._now()), job_id, profile),
            ).rowcount
            row = conn.execute("SELECT * FROM scan_jobs WHERE id = ?", (job_id,)).fetchone()
        if updated == 0 or row is None:
            if row is None:
                reason = "the job does not exist"
            elif row["profile"] != profile:
                reason = "the job belongs to another profile"
            else:
                reason = f"the job is {row['status']}, not running"
            raise JobNotOwnedError(job_id, reason)
        return _normalize_job(row)

    def touch_job(self, job_id: str) -> bool:
        """生きていることを示す時刻を更新する。更新できたら True、``running`` でなければ False（ジョブを失った）。"""
        with closing(self._connect()) as conn:
            cursor = conn.execute(
                "UPDATE scan_jobs SET heartbeat_at = ? WHERE id = ? AND status = 'running'",
                (_iso_z(self._now()), job_id),
            )
        return cursor.rowcount > 0

    def fail_stale_jobs(self, ttl_seconds: float | None = None, reason: str = _STALE_JOB_REASON) -> int:
        """全プロファイルの時間切れの未終了のジョブを failed にし、更新した件数を返す。"""
        ttl = JOB_TTL_SECONDS if ttl_seconds is None else ttl_seconds
        with closing(self._connect()) as conn:
            return self._fail_stale_in_transaction(conn, ttl, reason)

    def finish_job_if_running(
        self,
        job_id: str,
        status: str,
        exit_code: int | None = None,
        error_message: str = "",
        summary: dict[str, Any] | None = None,
    ) -> bool:
        """未終了のジョブだけを、条件付きの UPDATE で終了状態にする。更新したら True。

        すでに終わっているジョブ（failed にされた、取り消された、など）は上書きせず False を返す。
        """
        if status not in ("succeeded", "failed"):
            raise ValueError(f"Invalid finished job status: {status}")
        summary_json = json.dumps(summary or {}, ensure_ascii=False)
        with closing(self._connect()) as conn:
            cursor = conn.execute(
                """
                UPDATE scan_jobs
                SET status = ?, finished_at = ?, exit_code = ?, error_message = ?, summary_json = ?
                WHERE id = ? AND status IN ('queued', 'running')
                """,
                (status, _iso_z(self._now()), exit_code, error_message, summary_json, job_id),
            )
        return cursor.rowcount > 0

    def finish_job(
        self,
        job_id: str,
        status: str,
        exit_code: int | None = None,
        error_message: str = "",
        summary: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """未終了のジョブを終了状態へ更新し、今のジョブを返す。終わっているジョブは上書きしない。

        更新したかどうかを知りたいときは ``finish_job_if_running`` を使う。
        """
        self.finish_job_if_running(job_id, status, exit_code, error_message, summary)
        return self.get_job(job_id)

    def cancel_job(self, job_id: str, reason: str = "Scan job cancelled by operator.") -> bool:
        """未終了のジョブだけを、条件付きの UPDATE で cancelled にする。更新できたら True。

        取り消しは失敗（``failed``）とは別の終了状態にする。画面が、利用者の操作による終了と、障害による終了を
        区別して見せるため。``finish_job_if_running`` は ``cancelled`` を受け付けない（取り消しはこの関数だけが行う）。

        持ち主のスキャンの CLI は、次の ``touch_job`` が False を返して気づき、結果を保存せずに終わる。
        """
        with closing(self._connect()) as conn:
            cursor = conn.execute(
                "UPDATE scan_jobs SET status = 'cancelled', finished_at = ?, error_message = ? "
                "WHERE id = ? AND status IN ('queued', 'running')",
                (_iso_z(self._now()), reason, job_id),
            )
        return cursor.rowcount > 0

    def is_job_running(self, job_id: str) -> bool:
        """ジョブが ``running`` か。"""
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT 1 FROM scan_jobs WHERE id = ? AND status = 'running'", (job_id,)).fetchone()
        return row is not None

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

    def relay_create_room(self, tenant_id: str | None, room_id: str) -> None:
        """@csu/relay の Room を作成する（既存時は何もしない）。"""
        clean_tenant, clean_room, room_key = _normalize_relay_room_key(tenant_id, room_id)
        now_iso = _utc_now_iso()
        initial_state = {
            "tenantId": clean_tenant,
            "roomId": clean_room,
            "controlSeq": 0,
            "control": {"sendFilter": {"mode": "NONE"}, "holderId": None},
            "leaseExpiresAt": None,
            "eventSeq": 0,
        }
        state_json = json.dumps(initial_state, ensure_ascii=False, separators=(",", ":"))
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    "INSERT OR IGNORE INTO relay_rooms (room_key, state_json, updated_at) VALUES (?, ?, ?)",
                    (room_key, state_json, now_iso),
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def relay_get_room(self, tenant_id: str | None, room_id: str) -> dict[str, Any] | None:
        """@csu/relay の Room 状態スナップショットを返す。未作成時は None。"""
        _, _, room_key = _normalize_relay_room_key(tenant_id, room_id)
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT state_json FROM relay_rooms WHERE room_key = ?", (room_key,)).fetchone()
        if row is None:
            return None
        return _persisted_room_state(json.loads(row["state_json"]))

    def relay_get_control_response(
        self,
        tenant_id: str | None,
        room_id: str,
        request_id: str,
        now: int,
    ) -> int | None:
        """冪等リクエスト ID に対応する確定済み controlSeq を返す（期限切れは削除）。"""
        _, _, room_key = _normalize_relay_room_key(tenant_id, room_id)
        clean_request_id = _require_non_empty_str(request_id, "requestId")
        now_ms = _require_int(now, "now")
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                room_exists = conn.execute("SELECT 1 FROM relay_rooms WHERE room_key = ?", (room_key,)).fetchone()
                if room_exists is None:
                    conn.execute("COMMIT")
                    return None
                conn.execute(
                    "DELETE FROM relay_control_responses WHERE room_key = ? AND expires_at <= ?",
                    (room_key, now_ms),
                )
                row = conn.execute(
                    "SELECT control_seq FROM relay_control_responses WHERE room_key = ? AND request_id = ?",
                    (room_key, clean_request_id),
                ).fetchone()
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return int(row["control_seq"]) if row is not None else None

    def relay_commit_control(self, payload: dict[str, Any]) -> dict[str, Any]:
        """CAS 検査（controlSeq / holderId / leaseExpiresAt）付きで制御状態と冪等応答を原子的に確定する。"""
        if not isinstance(payload, dict):
            raise ValueError("payload must be an object.")
        _, _, room_key = _extract_room_key(payload.get("room"))
        expected_control_seq = _require_int(payload.get("expectedControlSeq"), "expectedControlSeq", min_value=0)
        expected_holder_id = _require_optional_str(payload.get("expectedHolderId"), "expectedHolderId")
        expected_lease_expires_at = _require_optional_int(
            payload.get("expectedLeaseExpiresAt"), "expectedLeaseExpiresAt"
        )
        next_control_seq = _require_int(payload.get("nextControlSeq"), "nextControlSeq", min_value=0)
        next_control = _validate_control_state(payload.get("nextControl"))
        next_lease_expires_at = _require_optional_int(payload.get("nextLeaseExpiresAt"), "nextLeaseExpiresAt")
        now_ms = _require_int(payload.get("now"), "now")

        idempotency = payload.get("idempotency")
        idem_req_id: str | None = None
        idem_expires_at: int | None = None
        if idempotency is not None:
            if not isinstance(idempotency, dict):
                raise ValueError("idempotency must be an object.")
            idem_req_id = _require_non_empty_str(idempotency.get("requestId"), "idempotency.requestId")
            idem_expires_at = _require_int(idempotency.get("expiresAt"), "idempotency.expiresAt")

        now_iso = _utc_now_iso()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT state_json FROM relay_rooms WHERE room_key = ?", (room_key,)).fetchone()
                if row is None:
                    conn.execute("ROLLBACK")
                    return {"ok": False, "reason": "ROOM_NOT_FOUND"}

                state = json.loads(row["state_json"])
                if (
                    state.get("controlSeq") != expected_control_seq
                    or state.get("control", {}).get("holderId") != expected_holder_id
                    or state.get("leaseExpiresAt") != expected_lease_expires_at
                ):
                    conn.execute("ROLLBACK")
                    return {"ok": False, "reason": "CONFLICT"}

                state["controlSeq"] = next_control_seq
                state["control"] = next_control
                state["leaseExpiresAt"] = next_lease_expires_at
                conn.execute(
                    "UPDATE relay_rooms SET state_json = ?, updated_at = ? WHERE room_key = ?",
                    (json.dumps(state, ensure_ascii=False, separators=(",", ":")), now_iso, room_key),
                )
                conn.execute(
                    "DELETE FROM relay_control_responses WHERE room_key = ? AND expires_at <= ?",
                    (room_key, now_ms),
                )
                if idem_req_id is not None and idem_expires_at is not None:
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO relay_control_responses
                            (room_key, request_id, control_seq, expires_at)
                        VALUES (?, ?, ?, ?)
                        """,
                        (room_key, idem_req_id, next_control_seq, idem_expires_at),
                    )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return {"ok": True}

    def relay_append_events(self, payload: dict[str, Any]) -> dict[str, Any]:
        """controlSeq 検証と (targetId, eventId) 重複排除を単一トランザクションで原子的に実行する。"""
        if not isinstance(payload, dict):
            raise ValueError("payload must be an object.")
        _, _, room_key = _extract_room_key(payload.get("room"))
        expected_control_seq = _require_int(payload.get("expectedControlSeq"), "expectedControlSeq", min_value=0)
        target_id = _require_non_empty_str(payload.get("targetId"), "targetId")
        raw_events = payload.get("events")
        if not isinstance(raw_events, list):
            raise ValueError("events must be an array.")

        normalized_events: list[tuple[str, dict[str, Any]]] = []
        for item in raw_events:
            if not isinstance(item, dict) or not isinstance(item.get("payload"), dict):
                raise ValueError("each event needs eventId and payload object.")
            event_id = _require_non_empty_str(item.get("eventId"), "eventId")
            normalized_events.append((event_id, item["payload"]))

        now_iso = _utc_now_iso()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT state_json FROM relay_rooms WHERE room_key = ?", (room_key,)).fetchone()
                if row is None:
                    conn.execute("ROLLBACK")
                    return {"ok": False, "reason": "ROOM_NOT_FOUND"}

                state = json.loads(row["state_json"])
                current_seq = int(state["controlSeq"])
                if expected_control_seq > current_seq:
                    conn.execute("ROLLBACK")
                    return {"ok": False, "reason": "INVALID_CONTROL_SEQ"}
                if expected_control_seq < current_seq:
                    conn.execute("ROLLBACK")
                    return {
                        "ok": False,
                        "reason": "STALE_CONTROL_SEQ",
                        "currentControlSeq": current_seq,
                    }

                accepted: list[dict[str, Any]] = []
                appended = False
                for event_id, event_payload in normalized_events:
                    known = conn.execute(
                        """
                        SELECT event_seq FROM relay_event_dedup
                        WHERE room_key = ? AND target_id = ? AND event_id = ?
                        """,
                        (room_key, target_id, event_id),
                    ).fetchone()
                    if known is not None:
                        accepted.append({"eventId": event_id, "eventSeq": int(known["event_seq"])})
                        continue

                    state["eventSeq"] = int(state["eventSeq"]) + 1
                    next_event_seq = state["eventSeq"]
                    conn.execute(
                        """
                        INSERT INTO relay_event_dedup (room_key, target_id, event_id, event_seq)
                        VALUES (?, ?, ?, ?)
                        """,
                        (room_key, target_id, event_id, next_event_seq),
                    )
                    conn.execute(
                        """
                        INSERT INTO relay_events (room_key, seq, payload_json, created_at)
                        VALUES (?, ?, ?, ?)
                        """,
                        (
                            room_key,
                            next_event_seq,
                            json.dumps(
                                {"targetId": target_id, "eventId": event_id, "payload": event_payload},
                                ensure_ascii=False,
                            ),
                            now_iso,
                        ),
                    )
                    accepted.append({"eventId": event_id, "eventSeq": next_event_seq})
                    appended = True

                if appended:
                    conn.execute(
                        "UPDATE relay_rooms SET state_json = ?, updated_at = ? WHERE room_key = ?",
                        (json.dumps(state, ensure_ascii=False, separators=(",", ":")), now_iso, room_key),
                    )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise

        return {
            "ok": True,
            "accepted": accepted,
            "latestEventSeq": int(state["eventSeq"]),
            "appended": appended,
        }

    def relay_list_expired_lease_rooms(self, now: int) -> list[dict[str, Any]]:
        """指定時刻時点で lease 期限切れの RoomKey 一覧を返す。"""
        now_ms = _require_int(now, "now")
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT room_key, state_json FROM relay_rooms").fetchall()
        expired: list[dict[str, Any]] = []
        for row in rows:
            state = json.loads(row["state_json"])
            holder_id = state.get("control", {}).get("holderId")
            lease_expires_at = state.get("leaseExpiresAt")
            if holder_id is not None and lease_expires_at is not None and now_ms >= int(lease_expires_at):
                expired.append(_room_key_dict(row["room_key"], state))
        return expired

    def relay_next_lease_expiry(self) -> int | None:
        """次に期限切れとなる lease 時刻（ミリ秒）を返す。"""
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT state_json FROM relay_rooms").fetchall()
        next_expiry: int | None = None
        for row in rows:
            state = json.loads(row["state_json"])
            at = state.get("leaseExpiresAt")
            if at is not None:
                at_int = int(at)
                if next_expiry is None or at_int < next_expiry:
                    next_expiry = at_int
        return next_expiry
