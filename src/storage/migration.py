"""SQLite スキーマの版管理・移行・前の版との互換判定（ADR-005、#117 D-1）。

- スキーマの版は ``PRAGMA user_version`` に持つ。0 は版を記録する前の DB（または新しい DB）を表す。
- 互換の印（この DB を安全に使える最も古いスキーマの版）は ``schema_meta`` の表に持つ。
- DB を開くときは、表を作る前に版を確認する。古い DB は移行のコマンドを案内して止まる。
- 移行は運用者が ``storage.migrate_cli`` で流す。``BEGIN IMMEDIATE`` の中で、バックアップ、移行、版と印の更新を行う。
"""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import time
from typing import Literal

# 古い DB・互換でない DB・実行中ジョブで止まったときの終了コード（一覧は exit_codes.py）
from .exit_codes import EXIT_MIGRATION_BLOCKED, EXIT_MIGRATION_REQUIRED, EXIT_SCHEMA_INCOMPATIBLE

MIGRATE_COMMAND = "python -m storage.migrate_cli"

_META_MIN_COMPATIBLE = "min_compatible_version"

# 版を記録する前（スキーマの版 0）の DB の形。新しい DB はこれに MIGRATIONS を順に流して作る。
BASELINE_STATEMENTS: tuple[str, ...] = (
    """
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
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_urls_profile ON urls (profile)",
    """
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
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_scan_jobs_profile_started ON scan_jobs (profile, started_at DESC)",
    """
    CREATE TABLE IF NOT EXISTS relay_rooms (
        room_key TEXT PRIMARY KEY,
        state_json TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS relay_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        room_key TEXT NOT NULL,
        seq INTEGER NOT NULL,
        payload_json TEXT NOT NULL,
        created_at TEXT NOT NULL,
        UNIQUE(room_key, seq)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS relay_control_responses (
        room_key TEXT NOT NULL,
        request_id TEXT NOT NULL,
        control_seq INTEGER NOT NULL,
        expires_at INTEGER NOT NULL,
        PRIMARY KEY (room_key, request_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_relay_control_responses_expires ON relay_control_responses (expires_at)",
    """
    CREATE TABLE IF NOT EXISTS relay_event_dedup (
        room_key TEXT NOT NULL,
        target_id TEXT NOT NULL,
        event_id TEXT NOT NULL,
        event_seq INTEGER NOT NULL,
        PRIMARY KEY (room_key, target_id, event_id)
    )
    """,
)


@dataclass(frozen=True)
class Migration:
    """1つのスキーマの版へ上げる移行。

    ``min_compatible_version`` は、この移行のあとの DB を安全に使える最も古いスキーマの版。
    前の版でも使える変更（表・列・インデックスの追加など）では、直前の移行と同じ値にする。
    前の版では使えない変更をするときだけ、この移行の ``version`` まで上げる。
    """

    version: int
    description: str
    min_compatible_version: int
    statements: tuple[str, ...]


MIGRATIONS: tuple[Migration, ...] = (
    Migration(
        version=1,
        description="スキーマの版と互換の印を記録する表 schema_meta を追加する",
        min_compatible_version=1,
        statements=("CREATE TABLE IF NOT EXISTS schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",),
    ),
    Migration(
        version=2,
        description="cheacker_url.json の取り込み記録の表 url_imports を追加する",
        min_compatible_version=1,
        statements=(
            """
            CREATE TABLE IF NOT EXISTS url_imports (
                profile TEXT PRIMARY KEY,
                imported_at TEXT NOT NULL,
                source_name TEXT NOT NULL,
                url_count INTEGER NOT NULL
            )
            """,
        ),
    ),
    Migration(
        version=3,
        description=(
            "プロファイルの設定の表 profile_config、DB 全体の通し番号の表 revision_sequence、"
            "config.yaml の取り込み記録の表 config_imports を追加する"
        ),
        # 取り込んだ config.yaml の名前を .imported に変えるため、版 2 のコードに戻すとプロファイルの設定を読めず、
        # 共通の設定で動く（メール通知や撮影が始まることがある）。前の版では安全に使えないため、印を 3 に上げる
        min_compatible_version=3,
        statements=(
            """
            CREATE TABLE IF NOT EXISTS profile_config (
                profile TEXT NOT NULL,
                section TEXT NOT NULL,
                value_json TEXT,
                revision INTEGER NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (profile, section)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS revision_sequence (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                value INTEGER NOT NULL
            )
            """,
            "INSERT OR IGNORE INTO revision_sequence (id, value) VALUES (1, 0)",
            """
            CREATE TABLE IF NOT EXISTS config_imports (
                profile TEXT PRIMARY KEY,
                imported_at TEXT NOT NULL,
                source_name TEXT NOT NULL,
                section_count INTEGER NOT NULL
            )
            """,
        ),
    ),
    Migration(
        version=4,
        description=(
            "scan_jobs に生きていることを示す時刻の列 heartbeat_at と、同じプロファイルの未終了のジョブを1件に限る"
            "部分一意インデックス idx_scan_jobs_active_profile を追加する"
        ),
        # 前の版（版 3）のコードは heartbeat_at を読み書きせず、登録は列を明記した INSERT で、登録の前に未終了のジョブが
        # ないことを確かめるため、列とインデックスがあっても動く。前の版の起動時の一括 failed は履歴を変えるだけで、
        # データは失われない。前の版でも使えるため、印は 3 のまま上げない（WCM-DS-001 の 11.4）
        min_compatible_version=3,
        statements=(
            "ALTER TABLE scan_jobs ADD COLUMN heartbeat_at TEXT",
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_scan_jobs_active_profile "
            "ON scan_jobs (profile) WHERE status IN ('queued', 'running')",
        ),
    ),
    Migration(
        version=5,
        description=(
            "不要になった relay の4つの表"
            "（relay_rooms・relay_events・relay_control_responses・relay_event_dedup）を削除する"
        ),
        # 前の版（版 4 以下）のコードは /api/relay-store/* と SQLiteStateStore.relay_* を持ち、
        # relay_* の表が無い DB を安全に使えないため互換の印を 5 に上げる（ADR-004 2.3 / ADR-005 2.4）
        min_compatible_version=5,
        statements=(
            "DROP TABLE IF EXISTS relay_rooms",
            "DROP TABLE IF EXISTS relay_events",
            "DROP TABLE IF EXISTS relay_control_responses",
            "DROP TABLE IF EXISTS relay_event_dedup",
        ),
    ),
)

RELAY_TABLES: tuple[str, ...] = (
    "relay_rooms",
    "relay_events",
    "relay_control_responses",
    "relay_event_dedup",
)
RELAY_DROP_VERSION = 5

# 同じプロファイルの未終了のジョブを1件に限る部分一意インデックスを足した版。これより前の DB には、
# 同じプロファイルの未終了のジョブが複数ある場合があり、インデックスを作れない
ACTIVE_JOB_INDEX_VERSION = 4

SCHEMA_VERSION = MIGRATIONS[-1].version


class SchemaError(RuntimeError):
    """スキーマの版が原因で DB を開けない、または移行できない場合の基底クラス。"""

    exit_code: int = 1


class SchemaMigrationRequiredError(SchemaError):
    """DB のスキーマの版がコードより古く、移行が必要な場合に送出される。"""

    exit_code = EXIT_MIGRATION_REQUIRED

    def __init__(self, db_path: Path, db_version: int) -> None:
        self.db_path = db_path
        self.db_version = db_version
        super().__init__(
            f"データベース '{db_path}' のスキーマの版 ({db_version}) が、このコードの版 ({SCHEMA_VERSION}) より"
            "古いため開けません。実行中のスキャンと OS の定期タスクを止めてから、"
            f"移行のコマンドを実行してください（src を PYTHONPATH に含める）: {MIGRATE_COMMAND} --db {db_path}"
            "（内容だけ確かめるときは --dry-run を付ける）"
        )


class SchemaIncompatibleError(SchemaError):
    """DB を安全に開けない場合（互換でない新しい版、schema_meta の欠落など）に送出される。"""

    exit_code = EXIT_SCHEMA_INCOMPATIBLE

    def __init__(self, db_path: Path, reason: str) -> None:
        self.db_path = db_path
        self.reason = reason
        super().__init__(f"データベース '{db_path}' は開けません。{reason}")


class MigrationBlockedError(SchemaError):
    """運用者の確認が必要な状態のため、移行を始めずに止めた場合に送出される。"""

    exit_code = EXIT_MIGRATION_BLOCKED

    def __init__(
        self,
        db_path: Path,
        running_jobs: list[dict[str, str]],
        *,
        duplicate: bool = False,
        relay_row_counts: dict[str, int] | None = None,
    ) -> None:
        self.db_path = db_path
        self.running_jobs = running_jobs
        self.relay_row_counts = dict(relay_row_counts or {})
        parts: list[str] = []
        if running_jobs:
            listed = "、".join(
                f"{j['id']}（{j['profile']}、{j['status']}、開始 {j['started_at']}）" for j in running_jobs
            )
            if duplicate:
                parts.append(
                    f"同じプロファイルに未終了のスキャンジョブが複数あります（{len(running_jobs)} 件）: {listed}。"
                    "未終了のジョブを1件に限るインデックスを作れません。動いているジョブがないことを確かめたうえで、"
                    "--confirm-fail-running-jobs を付けて再実行してください"
                    "（プロファイルごとに最も新しい1件を残し、古いジョブを failed にして移行します）。"
                )
            else:
                parts.append(
                    f"未終了のスキャンジョブが {len(running_jobs)} 件あります: {listed}。"
                    "前の版の記録には生きていることを示す時刻がなく、動いているかを判定できません。"
                    "動いていないことを確かめたうえで、--confirm-fail-running-jobs を付けて再実行してください"
                    "（これらのジョブを failed にして移行します）。"
                )
        non_empty_relay = {name: count for name, count in self.relay_row_counts.items() if count > 0}
        if non_empty_relay:
            summary = "、".join(f"{name}: {count} 件" for name, count in non_empty_relay.items())
            parts.append(
                f"削除対象の relay の表に行が残っています（{summary}）。"
                "不要であることを確かめたうえで --confirm-drop-relay-tables を付けて再実行してください。"
            )
        super().__init__(" ".join(parts))


@dataclass(frozen=True)
class DatabaseState:
    """DB を開いた直後に調べた、スキーマの版に関する状態。"""

    user_version: int
    has_urls: bool
    has_schema_meta: bool
    min_compatible_version: int | None


@dataclass(frozen=True)
class OpenDecision:
    """DB の状態から決めた、開くときの動作。"""

    action: Literal["create", "migrate", "open"]
    from_version: int


@dataclass
class MigrationReport:
    """移行のコマンドの結果（ドライランでは、行う予定の内容）。"""

    db_path: Path
    from_version: int
    to_version: int
    dry_run: bool
    created: bool = False
    up_to_date: bool = False
    blocked: bool = False
    applied: list[str] = field(default_factory=list)
    running_jobs: list[dict[str, str]] = field(default_factory=list)
    # running_jobs の意味。all: 版 0 の未終了のジョブすべて、duplicate: 同じプロファイルに未終了のジョブが複数ある分
    running_jobs_kind: Literal["", "all", "duplicate"] = ""
    failed_jobs: int = 0
    jobs_blocked: bool = False
    relay_row_counts: dict[str, int] = field(default_factory=dict)
    relay_blocked: bool = False
    dropped_relay_tables: list[str] = field(default_factory=list)
    min_compatible_version: int | None = None
    backup_path: Path | None = None


def enable_wal(conn: sqlite3.Connection, *, timeout_seconds: float = 5.0) -> None:
    """WAL モードにする。複数のプロセスが同時に新しい DB を開くと、モードの切り替えだけは待機時間が効かず
    ``database is locked`` になるため、すでに WAL なら切り替えず、ロックの間は短く待って再試行する。"""
    deadline = time.monotonic() + timeout_seconds
    while True:
        try:
            if str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "wal":
                return
            conn.execute("PRAGMA journal_mode=WAL")
            return
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc).lower() or time.monotonic() >= deadline:
                raise
            time.sleep(0.05)


def _rollback_quietly(conn: sqlite3.Connection) -> None:
    try:
        conn.execute("ROLLBACK")
    except sqlite3.OperationalError:
        # すでにトランザクションが終わっている場合は、元の例外を優先する
        pass


def inspect_database(conn: sqlite3.Connection) -> DatabaseState:
    """表を作る前に、スキーマの版と互換の印を読む。"""
    own_transaction = not conn.in_transaction
    if own_transaction:
        # 複数の問い合わせ（user_version / sqlite_master / schema_meta）で別スナップショットを読まないよう固定する
        conn.execute("BEGIN")
    try:
        user_version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        has_schema_meta = "schema_meta" in tables
        min_compatible: int | None = None
        if has_schema_meta:
            row = conn.execute("SELECT value FROM schema_meta WHERE key = ?", (_META_MIN_COMPATIBLE,)).fetchone()
            if row is not None:
                try:
                    min_compatible = int(row[0])
                except (TypeError, ValueError):
                    min_compatible = None
        return DatabaseState(
            user_version=user_version,
            has_urls="urls" in tables,
            has_schema_meta=has_schema_meta,
            min_compatible_version=min_compatible,
        )
    finally:
        if own_transaction:
            _rollback_quietly(conn)


def decide(state: DatabaseState, db_path: Path) -> OpenDecision:
    """DB の状態から、新しく作る・移行が必要・そのまま開く、のどれかを決める。開けない場合は例外にする。"""
    if state.user_version == 0:
        if not state.has_urls:
            return OpenDecision("create", 0)
        return OpenDecision("migrate", 0)

    if state.user_version < 0:
        raise SchemaIncompatibleError(db_path, f"スキーマの版 ({state.user_version}) が不正です。")
    if not state.has_schema_meta or state.min_compatible_version is None:
        raise SchemaIncompatibleError(
            db_path,
            f"スキーマの版は {state.user_version} ですが、互換の印（schema_meta）がありません。"
            "手で編集したか、移行に不具合があった可能性があります。移行のコマンドが取ったバックアップを戻すか、"
            "新しい版を使ってください。",
        )
    if state.user_version == SCHEMA_VERSION:
        return OpenDecision("open", state.user_version)
    if state.user_version < SCHEMA_VERSION:
        return OpenDecision("migrate", state.user_version)
    if state.min_compatible_version <= SCHEMA_VERSION:
        return OpenDecision("open", state.user_version)
    raise SchemaIncompatibleError(
        db_path,
        f"スキーマの版 ({state.user_version}) はこのコードの版 ({SCHEMA_VERSION}) より新しく、"
        f"互換の印 ({state.min_compatible_version}) がこのコードの版を上回っています。"
        "移行のコマンドが取ったバックアップを戻すか、新しい版を使ってください。",
    )


def _apply_migrations(conn: sqlite3.Connection, from_version: int) -> list[Migration]:
    """from_version より新しい移行を、1文ずつ流す（executescript は開いているトランザクションを閉じるため使わない）。"""
    applied = [m for m in MIGRATIONS if m.version > from_version]
    for migration in applied:
        for statement in migration.statements:
            conn.execute(statement)
    return applied


def _write_version_and_mark(conn: sqlite3.Connection, applied: list[Migration], current_mark: int | None) -> int:
    """スキーマの版と互換の印を書く。互換の印は上げるだけで、下げない。"""
    new_mark = max([current_mark or 0, *(m.min_compatible_version for m in applied)])
    conn.execute(f"PRAGMA user_version = {int(SCHEMA_VERSION)}")
    conn.execute(
        "INSERT OR REPLACE INTO schema_meta (key, value) VALUES (?, ?)",
        (_META_MIN_COMPATIBLE, str(new_mark)),
    )
    return new_mark


def _create_latest_schema(conn: sqlite3.Connection) -> tuple[list[Migration], int]:
    for statement in BASELINE_STATEMENTS:
        conn.execute(statement)
    applied = _apply_migrations(conn, 0)
    return applied, _write_version_and_mark(conn, applied, None)


def ensure_database(conn: sqlite3.Connection, db_path: Path) -> None:
    """DB を開くときの確認。新しい DB だけを最新の形で作り、古い DB や互換でない DB は例外で止める。"""
    enable_wal(conn)
    decision = decide(inspect_database(conn), db_path)
    if decision.action == "open":
        return
    if decision.action == "migrate":
        raise SchemaMigrationRequiredError(db_path, decision.from_version)

    # 新しい DB。複数のプロセスが同時に起動しても1回だけ作るよう、書き込みのロックを取ってから確かめ直す
    conn.execute("BEGIN IMMEDIATE")
    try:
        decision = decide(inspect_database(conn), db_path)
        if decision.action == "create":
            _create_latest_schema(conn)
        conn.execute("COMMIT")
    except Exception:
        _rollback_quietly(conn)
        raise
    if decision.action == "migrate":
        raise SchemaMigrationRequiredError(db_path, decision.from_version)


def _list_unfinished_jobs(conn: sqlite3.Connection) -> list[dict[str, str]]:
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "scan_jobs" not in tables:
        return []
    rows = conn.execute(
        "SELECT id, profile, status, started_at FROM scan_jobs "
        "WHERE status IN ('queued', 'running') ORDER BY started_at"
    ).fetchall()
    return [{"id": r[0], "profile": r[1], "status": r[2], "started_at": r[3]} for r in rows]


def _list_duplicate_unfinished_jobs(conn: sqlite3.Connection) -> tuple[list[dict[str, str]], list[str]]:
    """同じプロファイルに未終了のジョブが2件以上ある分を返す。

    戻り値は (対象のプロファイルの未終了のジョブの一覧, failed にするジョブの ID)。
    failed にするのは、プロファイルごとに最も新しい1件を除いた分（開始が同じなら ID が大きい方を残す）。
    """
    jobs = _list_unfinished_jobs(conn)
    by_profile: dict[str, list[dict[str, str]]] = {}
    for job in jobs:
        by_profile.setdefault(job["profile"], []).append(job)
    listed: list[dict[str, str]] = []
    to_fail: list[str] = []
    for profile_jobs in by_profile.values():
        if len(profile_jobs) < 2:
            continue
        ordered = sorted(profile_jobs, key=lambda j: (j["started_at"], j["id"]))
        listed.extend(ordered)
        to_fail.extend(j["id"] for j in ordered[:-1])
    return listed, to_fail


def backup_database(db_path: Path, now: datetime) -> Path:
    """別の接続から ``Connection.backup`` で、DB と同じディレクトリへバックアップを取る（取り込み直しも使う）。"""
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    candidate = db_path.with_name(f"{db_path.name}.bak-{stamp}")
    counter = 1
    while candidate.exists():
        candidate = db_path.with_name(f"{db_path.name}.bak-{stamp}-{counter}")
        counter += 1
    try:
        with (
            closing(sqlite3.connect(str(db_path), timeout=5.0)) as source,
            closing(sqlite3.connect(str(candidate))) as dest,
        ):
            source.backup(dest)
    except sqlite3.Error:
        candidate.unlink(missing_ok=True)
        raise
    return candidate


def _count_relay_table_rows(conn: sqlite3.Connection) -> dict[str, int]:
    """存在する relay の4つの表ごとの件数を返す（削除前の確認表示用、ADR-005 2.4）。"""
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    counts: dict[str, int] = {}
    for table in RELAY_TABLES:
        if table in tables:
            row = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
            counts[table] = int(row[0]) if row is not None else 0
    return counts


def _migrate_locked(
    conn: sqlite3.Connection,
    db_path: Path,
    *,
    dry_run: bool,
    confirm_fail_running_jobs: bool,
    confirm_drop_relay_tables: bool,
    now: datetime,
) -> MigrationReport:
    state = inspect_database(conn)
    decision = decide(state, db_path)
    if decision.action == "open":
        return MigrationReport(
            db_path=db_path,
            from_version=state.user_version,
            to_version=state.user_version,
            dry_run=dry_run,
            up_to_date=True,
            min_compatible_version=state.min_compatible_version,
        )

    created = decision.action == "create"
    report = MigrationReport(
        db_path=db_path,
        from_version=decision.from_version,
        to_version=SCHEMA_VERSION,
        dry_run=dry_run,
        created=created,
    )

    # 前の版（スキーマの版 0）の記録には、生きていることを示す時刻がない。
    # 動いているかを判定できないため、運用者に確かめてもらう
    duplicate_to_fail: list[str] = []
    if decision.from_version == 0 and not created:
        report.running_jobs = _list_unfinished_jobs(conn)
        report.running_jobs_kind = "all"
    elif not created and decision.from_version < ACTIVE_JOB_INDEX_VERSION:
        # 同じプロファイルに未終了のジョブが複数あると、未終了のジョブを1件に限るインデックスを作れない
        report.running_jobs, duplicate_to_fail = _list_duplicate_unfinished_jobs(conn)
        report.running_jobs_kind = "duplicate" if report.running_jobs else ""

    if not created and decision.from_version < RELAY_DROP_VERSION:
        report.relay_row_counts = _count_relay_table_rows(conn)

    jobs_need_confirm = bool(report.running_jobs and not confirm_fail_running_jobs)
    relay_needs_confirm = bool(
        any(count > 0 for count in report.relay_row_counts.values()) and not confirm_drop_relay_tables
    )
    if jobs_need_confirm or relay_needs_confirm:
        if not dry_run:
            raise MigrationBlockedError(
                db_path,
                report.running_jobs if jobs_need_confirm else [],
                duplicate=report.running_jobs_kind == "duplicate",
                relay_row_counts=report.relay_row_counts if relay_needs_confirm else None,
            )
        report.blocked = True
        report.jobs_blocked = jobs_need_confirm
        report.relay_blocked = relay_needs_confirm

    if not dry_run and not created:
        report.backup_path = backup_database(db_path, now)

    if report.running_jobs and confirm_fail_running_jobs:
        finished_at = now.isoformat().replace("+00:00", "Z")
        if report.running_jobs_kind == "duplicate":
            for job_id in duplicate_to_fail:
                conn.execute(
                    "UPDATE scan_jobs SET status = 'failed', finished_at = ?, error_message = ? "
                    "WHERE id = ? AND status IN ('queued', 'running')",
                    (
                        finished_at,
                        "スキーマの移行のとき、同じプロファイルの未終了のジョブが複数あり、運用者の確認のうえで古い方を終了した",
                        job_id,
                    ),
                )
            report.failed_jobs = len(duplicate_to_fail)
        else:
            failed = conn.execute(
                "UPDATE scan_jobs SET status = 'failed', finished_at = ?, error_message = ? "
                "WHERE status IN ('queued', 'running')",
                (finished_at, "スキーマの移行のとき、運用者の確認のうえで、動いていないとみなして終了した"),
            )
            report.failed_jobs = failed.rowcount

    if report.blocked:
        # ドライランで確認が要る場合。実際に流すと、重複した未終了のジョブでインデックスを作れず失敗するため、
        # 流さずに行う予定の移行の一覧だけを示す
        pending = [m for m in MIGRATIONS if m.version > decision.from_version]
        report.applied = [f"版 {m.version}: {m.description}" for m in pending]
        report.min_compatible_version = max(
            [state.min_compatible_version or 0, *(m.min_compatible_version for m in pending)]
        )
        return report

    if created:
        applied, report.min_compatible_version = _create_latest_schema(conn)
    else:
        applied = _apply_migrations(conn, decision.from_version)
        report.min_compatible_version = _write_version_and_mark(conn, applied, state.min_compatible_version)
        if any(m.version == RELAY_DROP_VERSION for m in applied):
            report.dropped_relay_tables = [t for t in RELAY_TABLES if t in report.relay_row_counts]
    report.applied = [f"版 {m.version}: {m.description}" for m in applied]
    return report


def migrate_database(
    db_path: str | Path,
    *,
    dry_run: bool = False,
    confirm_fail_running_jobs: bool = False,
    confirm_drop_relay_tables: bool = False,
    now: datetime | None = None,
) -> MigrationReport:
    """DB を最新のスキーマへ移行する。ドライランは同じ処理を流して ROLLBACK し、何も変えない。"""
    path = Path(db_path)
    if not path.is_file():
        raise FileNotFoundError(f"データベースが見つかりません: {path}")
    moment = now if now is not None else datetime.now(timezone.utc)

    with closing(sqlite3.connect(str(path), timeout=5.0, isolation_level=None)) as conn:
        conn.execute("PRAGMA busy_timeout=5000")
        if not dry_run:
            # WAL はトランザクションの中では設定できない。ドライランは DB のファイルを変えないため設定しない
            enable_wal(conn)
        conn.execute("BEGIN IMMEDIATE")
        try:
            report = _migrate_locked(
                conn,
                path,
                dry_run=dry_run,
                confirm_fail_running_jobs=confirm_fail_running_jobs,
                confirm_drop_relay_tables=confirm_drop_relay_tables,
                now=moment,
            )
            conn.execute("ROLLBACK" if dry_run or report.up_to_date else "COMMIT")
        except Exception:
            _rollback_quietly(conn)
            raise
    return report
