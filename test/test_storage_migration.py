"""DB スキーマの版管理・移行・前の版との互換判定（ADR-005）のテスト。"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import threading
from typing import Any, cast

import pytest

from storage import (
    SCHEMA_VERSION,
    MigrationBlockedError,
    SchemaIncompatibleError,
    SchemaMigrationRequiredError,
    SQLiteStateStore,
    migrate_database,
)
from storage.migrate_cli import main as migrate_cli_main
import storage.migration as migration
from storage.migration import BASELINE_STATEMENTS, Migration
from web_api import server

NOW = datetime(2026, 12, 3, 1, 2, 3, tzinfo=timezone.utc)
# 今のコードの最新の版が書く互換の印（版 5 で 5 に上げた）
LATEST_MARK = max(m.min_compatible_version for m in migration.MIGRATIONS)


def _make_legacy_db(path: Path, *, running_jobs: int = 0) -> None:
    """版を記録する前（user_version=0）の DB を作る。"""
    conn = sqlite3.connect(str(path))
    try:
        for statement in BASELINE_STATEMENTS:
            conn.execute(statement)
        conn.execute(
            "INSERT INTO urls (profile, url, result_vl, created_at) VALUES ('jav', 'https://example.com/a', 'h1', 't')"
        )
        for i in range(running_jobs):
            conn.execute(
                "INSERT INTO scan_jobs (id, profile, status, trigger_source, started_at) "
                "VALUES (?, 'jav', 'running', 'web', ?)",
                (f"job-{i}", f"2026-12-0{i + 1}T00:00:00Z"),
            )
        conn.commit()
    finally:
        conn.close()


def _read(path: Path, sql: str) -> list[tuple]:
    conn = sqlite3.connect(str(path))
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def _tables(path: Path) -> set[str]:
    return {r[0] for r in _read(path, "SELECT name FROM sqlite_master WHERE type = 'table'")}


def _set_version(path: Path, version: int, mark: int | None) -> None:
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(f"PRAGMA user_version = {version}")
        if mark is None:
            conn.execute("DROP TABLE IF EXISTS schema_meta")
        else:
            conn.execute(
                "INSERT OR REPLACE INTO schema_meta (key, value) VALUES ('min_compatible_version', ?)", (str(mark),)
            )
        conn.commit()
    finally:
        conn.close()


def test_migrations_are_contiguous_and_marks_never_exceed_version():
    versions = [m.version for m in migration.MIGRATIONS]
    assert versions == list(range(1, len(versions) + 1))
    assert SCHEMA_VERSION == versions[-1]
    assert all(1 <= m.min_compatible_version <= m.version for m in migration.MIGRATIONS)
    marks = [m.min_compatible_version for m in migration.MIGRATIONS]
    assert marks == sorted(marks)


def test_new_database_is_created_at_latest_version(tmp_path):
    db = tmp_path / "data" / "state.db"
    SQLiteStateStore(db)

    assert _read(db, "PRAGMA user_version") == [(SCHEMA_VERSION,)]
    assert {"urls", "scan_jobs", "schema_meta", "profile_config", "revision_sequence", "config_imports"} <= _tables(db)
    assert _read(db, "SELECT value FROM schema_meta WHERE key = 'min_compatible_version'") == [(str(LATEST_MARK),)]
    assert _read(db, "SELECT id, value FROM revision_sequence") == [(1, 0)]
    assert _read(db, "PRAGMA journal_mode") == [("wal",)]
    # 2回目以降は何も変えずに開ける
    SQLiteStateStore(db)
    assert _read(db, "PRAGMA user_version") == [(SCHEMA_VERSION,)]


def test_empty_file_is_treated_as_new_database(tmp_path):
    db = tmp_path / "state.db"
    db.write_bytes(b"")
    SQLiteStateStore(db)
    assert _read(db, "PRAGMA user_version") == [(SCHEMA_VERSION,)]


def test_concurrent_open_of_new_database_creates_schema_once(tmp_path):
    db = tmp_path / "state.db"
    errors: list[BaseException] = []
    barrier = threading.Barrier(6)

    def _open() -> None:
        try:
            barrier.wait()
            SQLiteStateStore(db)
        except Exception as exc:  # noqa: BLE001 - スレッド内の失敗を集めて主スレッドで検証する
            errors.append(exc)

    threads = [threading.Thread(target=_open) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    assert _read(db, "PRAGMA user_version") == [(SCHEMA_VERSION,)]


def test_ensure_database_survives_concurrent_creation_commit_during_inspect(tmp_path):
    """初回チェックの user_version 読取と sqlite_master 読取の間に別接続が COMMIT しても誤判定しない。"""
    db = tmp_path / "state.db"
    writer = sqlite3.connect(str(db), timeout=5.0, isolation_level=None)
    reader = sqlite3.connect(str(db), timeout=5.0, isolation_level=None)
    try:
        migration.enable_wal(writer)
        writer.execute("BEGIN IMMEDIATE")
        migration._create_latest_schema(writer)
        committed = False

        class _CommitBetweenInspectQueries:
            def __getattr__(self, name: str) -> Any:
                return getattr(reader, name)

            def execute(self, sql: str, *args: Any, **kwargs: Any) -> sqlite3.Cursor:
                nonlocal committed
                if not committed and "sqlite_master" in sql:
                    # 別接続が user_version と表作成を COMMIT するタイミングを再現する
                    writer.execute("COMMIT")
                    committed = True
                return reader.execute(sql, *args, **kwargs)

        proxy = cast(sqlite3.Connection, _CommitBetweenInspectQueries())
        migration.ensure_database(proxy, db)
        assert committed is True
        assert not reader.in_transaction
        state = migration.inspect_database(reader)
        assert state.user_version == SCHEMA_VERSION
        assert state.has_urls is True
        assert state.has_schema_meta is True
        assert not reader.in_transaction
    finally:
        if writer.in_transaction:
            writer.execute("ROLLBACK")
        writer.close()
        reader.close()


def test_legacy_database_is_not_opened_and_is_left_untouched(tmp_path):
    db = tmp_path / "state.db"
    _make_legacy_db(db)

    with pytest.raises(SchemaMigrationRequiredError) as excinfo:
        SQLiteStateStore(db)

    assert excinfo.value.exit_code == migration.EXIT_MIGRATION_REQUIRED
    assert "storage.migrate_cli" in str(excinfo.value)
    assert _read(db, "PRAGMA user_version") == [(0,)]
    assert "schema_meta" not in _tables(db)


def test_migrate_legacy_database_takes_backup_and_keeps_data(tmp_path):
    db = tmp_path / "state.db"
    _make_legacy_db(db)

    report = migrate_database(db, now=NOW)

    assert (report.from_version, report.to_version) == (0, SCHEMA_VERSION)
    assert not report.created and not report.up_to_date
    assert report.min_compatible_version == LATEST_MARK
    assert report.backup_path is not None
    assert report.backup_path.name == "state.db.bak-20261203T010203Z"
    # バックアップは移行前の内容（版 0、schema_meta なし）
    assert _read(report.backup_path, "PRAGMA user_version") == [(0,)]
    assert "schema_meta" not in _tables(report.backup_path)
    assert _read(report.backup_path, "SELECT url FROM urls") == [("https://example.com/a",)]
    # 移行後の DB はデータを保ったまま開ける
    assert _read(db, "PRAGMA user_version") == [(SCHEMA_VERSION,)]
    store = SQLiteStateStore(db)
    assert [r["url"] for r in store.list_urls("jav")] == ["https://example.com/a"]


def test_second_backup_in_same_second_does_not_overwrite(tmp_path):
    db = tmp_path / "state.db"
    _make_legacy_db(db)
    (tmp_path / "state.db.bak-20261203T010203Z").write_text("existing", encoding="utf-8")

    report = migrate_database(db, now=NOW)

    assert report.backup_path is not None
    assert report.backup_path.name == "state.db.bak-20261203T010203Z-1"
    assert (tmp_path / "state.db.bak-20261203T010203Z").read_text(encoding="utf-8") == "existing"


def test_dry_run_reports_plan_and_changes_nothing(tmp_path):
    db = tmp_path / "state.db"
    _make_legacy_db(db)
    before = db.read_bytes()

    report = migrate_database(db, dry_run=True, now=NOW)

    assert report.dry_run and report.backup_path is None
    assert report.applied == [f"版 {m.version}: {m.description}" for m in migration.MIGRATIONS]
    assert _read(db, "PRAGMA user_version") == [(0,)]
    assert "schema_meta" not in _tables(db)
    assert list(tmp_path.glob("*.bak-*")) == []
    assert db.read_bytes() == before


def test_up_to_date_database_needs_no_migration_and_no_backup(tmp_path):
    db = tmp_path / "state.db"
    SQLiteStateStore(db)

    report = migrate_database(db, now=NOW)

    assert report.up_to_date and report.backup_path is None
    assert list(tmp_path.glob("*.bak-*")) == []


def test_migrate_creates_latest_schema_for_empty_database_without_backup(tmp_path):
    db = tmp_path / "state.db"
    db.write_bytes(b"")

    report = migrate_database(db, now=NOW)

    assert report.created and report.backup_path is None
    assert _read(db, "PRAGMA user_version") == [(SCHEMA_VERSION,)]


def test_migrate_missing_database_is_an_error(tmp_path):
    with pytest.raises(FileNotFoundError):
        migrate_database(tmp_path / "missing.db")


def test_unfinished_jobs_block_migration_until_confirmed(tmp_path):
    db = tmp_path / "state.db"
    _make_legacy_db(db, running_jobs=2)

    with pytest.raises(MigrationBlockedError) as excinfo:
        migrate_database(db, now=NOW)

    assert excinfo.value.exit_code == migration.EXIT_MIGRATION_BLOCKED
    assert [j["id"] for j in excinfo.value.running_jobs] == ["job-0", "job-1"]
    # 止まったときは、DB もバックアップも変わらない
    assert _read(db, "PRAGMA user_version") == [(0,)]
    assert list(tmp_path.glob("*.bak-*")) == []

    report = migrate_database(db, confirm_fail_running_jobs=True, now=NOW)

    assert report.failed_jobs == 2
    rows = _read(db, "SELECT status, finished_at, error_message FROM scan_jobs ORDER BY id")
    assert [r[0] for r in rows] == ["failed", "failed"]
    assert rows[0][1] == "2026-12-03T01:02:03Z"
    assert "運用者の確認" in rows[0][2]
    # バックアップは、failed にする前の内容
    assert report.backup_path is not None
    assert _read(report.backup_path, "SELECT DISTINCT status FROM scan_jobs") == [("running",)]


def test_dry_run_reports_blocking_jobs_without_raising(tmp_path):
    db = tmp_path / "state.db"
    _make_legacy_db(db, running_jobs=1)

    report = migrate_database(db, dry_run=True, now=NOW)

    assert report.blocked and len(report.running_jobs) == 1
    assert _read(db, "SELECT status FROM scan_jobs") == [("running",)]


def test_newer_database_with_compatible_mark_opens(tmp_path):
    db = tmp_path / "state.db"
    SQLiteStateStore(db)
    _set_version(db, SCHEMA_VERSION + 1, SCHEMA_VERSION)

    store = SQLiteStateStore(db)

    assert store.list_urls("jav") == []
    # 新しい版の DB は、古いコードの移行のコマンドでは何も変えない
    assert migrate_database(db, now=NOW).up_to_date


def test_newer_database_with_incompatible_mark_is_refused(tmp_path):
    db = tmp_path / "state.db"
    SQLiteStateStore(db)
    _set_version(db, SCHEMA_VERSION + 2, SCHEMA_VERSION + 1)

    with pytest.raises(SchemaIncompatibleError) as excinfo:
        SQLiteStateStore(db)

    assert excinfo.value.exit_code == migration.EXIT_SCHEMA_INCOMPATIBLE
    with pytest.raises(SchemaIncompatibleError):
        migrate_database(db, now=NOW)


def test_versioned_database_without_schema_meta_is_refused(tmp_path):
    db = tmp_path / "state.db"
    SQLiteStateStore(db)
    _set_version(db, SCHEMA_VERSION, None)

    with pytest.raises(SchemaIncompatibleError, match="schema_meta"):
        SQLiteStateStore(db)


def test_unknown_tables_and_columns_do_not_break_current_code(tmp_path):
    db = tmp_path / "state.db"
    SQLiteStateStore(db)
    conn = sqlite3.connect(str(db))
    try:
        conn.execute("CREATE TABLE future_table (id INTEGER PRIMARY KEY, note TEXT)")
        conn.execute("ALTER TABLE urls ADD COLUMN future_column TEXT")
        conn.execute("ALTER TABLE scan_jobs ADD COLUMN future_job_column TEXT")
        conn.commit()
    finally:
        conn.close()

    store = SQLiteStateStore(db)
    created = store.add_url("jav", "https://example.com/new")
    job = store.try_create_running_job("jav")
    store.finish_job(job["id"], "succeeded", exit_code=0)

    assert created["url"] == "https://example.com/new"
    assert [r["url"] for r in store.list_urls("jav")] == ["https://example.com/new"]
    assert store.get_job(job["id"])["status"] == "succeeded"


def test_version_3_adds_config_tables_and_raises_the_mark_to_3():
    v3 = migration.MIGRATIONS[2]
    assert v3.version == 3
    assert v3.min_compatible_version == 3


def _make_version_3_db(path: Path, monkeypatch, *, active_jobs: list[tuple[str, str, str]] | None = None) -> None:
    """版 3 のコードで作った DB（URL を1件、終了したジョブを1件、指定した未終了のジョブを持つ）を作る。

    ``active_jobs`` は (ID, プロファイル, 開始) の一覧。版 3 には heartbeat_at の列も部分一意インデックスもない。
    """
    with monkeypatch.context() as m:
        m.setattr(migration, "MIGRATIONS", migration.MIGRATIONS[:3])
        m.setattr(migration, "SCHEMA_VERSION", 3)
        store = SQLiteStateStore(path)
        store.add_url("jav", "https://example.com/v3")
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            "INSERT INTO scan_jobs (id, profile, status, trigger_source, started_at, finished_at, exit_code) "
            "VALUES ('done-0', 'jav', 'succeeded', 'web', '2026-12-01T00:00:00Z', '2026-12-01T00:01:00Z', 0)"
        )
        for job_id, profile, started_at in active_jobs or []:
            conn.execute(
                "INSERT INTO scan_jobs (id, profile, status, trigger_source, started_at) "
                "VALUES (?, ?, 'running', 'web', ?)",
                (job_id, profile, started_at),
            )
        conn.commit()
    finally:
        conn.close()


def _index_names(path: Path) -> set[str]:
    return {r[0] for r in _read(path, "SELECT name FROM sqlite_master WHERE type = 'index'")}


def _job_columns(path: Path) -> list[str]:
    return [r[1] for r in _read(path, "PRAGMA table_info(scan_jobs)")]


def test_version_4_adds_heartbeat_and_the_active_job_index_without_raising_the_mark():
    v4 = migration.MIGRATIONS[3]
    assert v4.version == 4
    # 前の版（版 3）のコードでも使える変更なので、版 4 単体では互換の印を 3 のまま上げない
    assert v4.min_compatible_version == 3
    joined = " ".join(v4.statements)
    assert "ADD COLUMN heartbeat_at TEXT" in joined
    assert "CREATE UNIQUE INDEX" in joined and "WHERE status IN ('queued', 'running')" in joined


def test_new_database_has_heartbeat_column_and_active_job_index_and_no_relay_tables(tmp_path):
    db = tmp_path / "state.db"
    SQLiteStateStore(db)

    assert "heartbeat_at" in _job_columns(db)
    assert "idx_scan_jobs_active_profile" in _index_names(db)
    assert not (set(migration.RELAY_TABLES) & _tables(db))
    assert _read(db, "SELECT value FROM schema_meta WHERE key = 'min_compatible_version'") == [(str(LATEST_MARK),)]


def test_version_3_database_is_migrated_to_latest_keeping_data(tmp_path, monkeypatch):
    db = tmp_path / "state.db"
    _make_version_3_db(db, monkeypatch)
    assert _read(db, "PRAGMA user_version") == [(3,)]
    assert "heartbeat_at" not in _job_columns(db)
    with pytest.raises(SchemaMigrationRequiredError):
        SQLiteStateStore(db)

    dry = migrate_database(db, dry_run=True, now=NOW)
    assert dry.applied == [f"版 {m.version}: {m.description}" for m in migration.MIGRATIONS[3:]]
    assert dry.running_jobs == [] and not dry.blocked
    assert dry.relay_row_counts == {t: 0 for t in migration.RELAY_TABLES}
    assert "heartbeat_at" not in _job_columns(db)

    report = migrate_database(db, now=NOW)

    assert (report.from_version, report.to_version) == (3, SCHEMA_VERSION)
    assert report.min_compatible_version == LATEST_MARK
    assert report.backup_path is not None
    assert "heartbeat_at" in _job_columns(db)
    assert "idx_scan_jobs_active_profile" in _index_names(db)
    assert not (set(migration.RELAY_TABLES) & _tables(db))
    assert _read(db, "PRAGMA user_version") == [(SCHEMA_VERSION,)]
    assert _read(db, "SELECT value FROM schema_meta WHERE key = 'min_compatible_version'") == [(str(LATEST_MARK),)]
    # 既存のジョブは、heartbeat_at が NULL のまま残る
    assert _read(db, "SELECT id, status, heartbeat_at FROM scan_jobs") == [("done-0", "succeeded", None)]
    store = SQLiteStateStore(db)
    assert [r["url"] for r in store.list_urls("jav")] == ["https://example.com/v3"]


def test_version_3_with_one_unfinished_job_per_profile_migrates_without_confirmation(tmp_path, monkeypatch):
    db = tmp_path / "state.db"
    _make_version_3_db(db, monkeypatch, active_jobs=[("a-0", "jav", "2026-12-02T00:00:00Z"), ("b-0", "other", "t")])

    report = migrate_database(db, now=NOW)

    assert report.failed_jobs == 0 and report.running_jobs == []
    # 未終了のジョブは、そのまま残る（生きていることを示す時刻がないため、時間切れで片づく）
    assert sorted(_read(db, "SELECT id, status FROM scan_jobs WHERE id != 'done-0'")) == [
        ("a-0", "running"),
        ("b-0", "running"),
    ]


def test_version_3_with_duplicate_unfinished_jobs_blocks_until_confirmed(tmp_path, monkeypatch):
    db = tmp_path / "state.db"
    _make_version_3_db(
        db,
        monkeypatch,
        active_jobs=[
            ("jav-old", "jav", "2026-12-01T00:00:00Z"),
            ("jav-new", "jav", "2026-12-02T00:00:00Z"),
            ("other-0", "other", "2026-12-01T00:00:00Z"),
        ],
    )

    with pytest.raises(MigrationBlockedError) as excinfo:
        migrate_database(db, now=NOW)

    assert excinfo.value.exit_code == migration.EXIT_MIGRATION_BLOCKED
    # 重なっているプロファイル（jav）の未終了のジョブだけを一覧にする
    assert [j["id"] for j in excinfo.value.running_jobs] == ["jav-old", "jav-new"]
    assert "同じプロファイルに未終了のスキャンジョブが複数" in str(excinfo.value)
    # 止まったときは、DB もバックアップも変わらない
    assert _read(db, "PRAGMA user_version") == [(3,)]
    assert "heartbeat_at" not in _job_columns(db)
    assert list(tmp_path.glob("*.bak-*")) == []

    report = migrate_database(db, confirm_fail_running_jobs=True, now=NOW)

    # プロファイルごとに最も新しい1件を残し、古い分だけ failed にする
    assert report.failed_jobs == 1
    rows = {r[0]: r for r in _read(db, "SELECT id, status, finished_at, error_message FROM scan_jobs")}
    assert rows["jav-old"][1] == "failed"
    assert rows["jav-old"][2] == "2026-12-03T01:02:03Z"
    assert "運用者の確認" in rows["jav-old"][3]
    assert rows["jav-new"][1] == "running"
    assert rows["other-0"][1] == "running"
    assert "idx_scan_jobs_active_profile" in _index_names(db)
    assert report.backup_path is not None
    assert _read(report.backup_path, "SELECT status FROM scan_jobs WHERE id = 'jav-old'") == [("running",)]
    # インデックスができたので、同じプロファイルの2つ目の未終了のジョブは直接 INSERT でも拒まれる
    conn = sqlite3.connect(str(db))
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO scan_jobs (id, profile, status, trigger_source, started_at) "
                "VALUES ('jav-3', 'jav', 'running', 'web', 't')"
            )
    finally:
        conn.close()


def test_dry_run_with_duplicate_unfinished_jobs_reports_without_raising_or_changing(tmp_path, monkeypatch):
    db = tmp_path / "state.db"
    _make_version_3_db(
        db,
        monkeypatch,
        active_jobs=[("jav-0", "jav", "2026-12-01T00:00:00Z"), ("jav-1", "jav", "2026-12-02T00:00:00Z")],
    )
    before = db.read_bytes()

    report = migrate_database(db, dry_run=True, now=NOW)

    assert report.blocked and report.running_jobs_kind == "duplicate"
    assert [j["id"] for j in report.running_jobs] == ["jav-0", "jav-1"]
    assert report.applied == [f"版 {m.version}: {m.description}" for m in migration.MIGRATIONS[3:]]
    assert report.min_compatible_version == LATEST_MARK
    assert db.read_bytes() == before


def test_cli_dry_run_and_run_show_duplicate_unfinished_jobs(tmp_path, monkeypatch, capsys):
    db = tmp_path / "state.db"
    _make_version_3_db(
        db,
        monkeypatch,
        active_jobs=[("jav-0", "jav", "2026-12-01T00:00:00Z"), ("jav-1", "jav", "2026-12-02T00:00:00Z")],
    )
    base = ["--base-dir", str(tmp_path)]

    assert migrate_cli_main(["--db", str(db), "--dry-run", *base]) == 0
    out = capsys.readouterr().out
    assert f"スキーマの版: 3 -> {SCHEMA_VERSION}" in out
    assert "同じプロファイルで重なっている未終了のスキャンジョブ: 2 件" in out
    assert "idx_scan_jobs_active_profile" in out
    assert "--confirm-fail-running-jobs" in out
    assert _read(db, "PRAGMA user_version") == [(3,)]

    assert migrate_cli_main(["--db", str(db), *base]) == migration.EXIT_MIGRATION_BLOCKED
    assert "同じプロファイルに未終了のスキャンジョブが複数" in capsys.readouterr().err

    assert migrate_cli_main(["--db", str(db), "--confirm-fail-running-jobs", *base]) == 0
    out = capsys.readouterr().out
    assert "未終了のジョブ 1 件を failed にしました" in out and "移行が完了しました" in out
    assert _read(db, "PRAGMA user_version") == [(SCHEMA_VERSION,)]


def test_cli_shows_version_4_and_5_changes_for_a_version_3_database(tmp_path, monkeypatch, capsys):
    db = tmp_path / "state.db"
    _make_version_3_db(db, monkeypatch, active_jobs=[("jav-0", "jav", "2026-12-01T00:00:00Z")])
    base = ["--base-dir", str(tmp_path)]

    assert migrate_cli_main(["--db", str(db), "--dry-run", *base]) == 0
    out = capsys.readouterr().out
    assert f"スキーマの版: 3 -> {SCHEMA_VERSION}" in out
    assert "版 4:" in out and "heartbeat_at" in out and "idx_scan_jobs_active_profile" in out
    assert "版 5:" in out and "relay" in out
    # 同じプロファイルに未終了のジョブが1件だけ・relay の表も 0 件なら確認なしで移行できる
    assert "未終了のスキャンジョブ" not in out and "--confirm-fail-running-jobs" not in out
    assert "--confirm-drop-relay-tables" not in out
    assert "heartbeat_at" not in _job_columns(db)

    assert migrate_cli_main(["--db", str(db), *base]) == 0
    out = capsys.readouterr().out
    assert "移行が完了しました" in out and "バックアップ" in out
    assert "heartbeat_at" in _job_columns(db)
    assert not (set(migration.RELAY_TABLES) & _tables(db))


def test_version_3_code_still_works_on_a_version_4_database(tmp_path, monkeypatch):
    """前の版（版 3）のコードの登録・一括 failed・終了は、版 4 の DB（列とインデックスの追加後）でも動く。"""
    db = tmp_path / "state.db"
    with monkeypatch.context() as m:
        m.setattr(migration, "MIGRATIONS", migration.MIGRATIONS[:4])
        m.setattr(migration, "SCHEMA_VERSION", 4)
        SQLiteStateStore(db)  # 版 4 の DB
    conn = sqlite3.connect(str(db))
    try:
        # 版 3 のコードの try_create_running_job: 列を明記した INSERT と、登録前の未終了のジョブの確認
        assert (
            conn.execute(
                "SELECT id FROM scan_jobs WHERE profile = 'jav' AND status IN ('queued', 'running')"
            ).fetchone()
            is None
        )
        conn.execute(
            "INSERT INTO scan_jobs (id, profile, status, trigger_source, started_at) "
            "VALUES ('old-code-job', 'jav', 'running', 'web', '2026-12-03T00:00:00Z')"
        )
        # 版 3 のコードの起動時の fail_interrupted_jobs と finish_job
        conn.execute(
            "UPDATE scan_jobs SET status = 'failed', finished_at = 't', error_message = 'x' "
            "WHERE status IN ('queued', 'running')"
        )
        conn.execute("SELECT * FROM scan_jobs WHERE id = 'old-code-job'").fetchone()
        conn.commit()
    finally:
        conn.close()

    monkeypatch.setattr(migration, "MIGRATIONS", migration.MIGRATIONS[:3])
    monkeypatch.setattr(migration, "SCHEMA_VERSION", 3)
    SQLiteStateStore(db)  # 印が 3 のままなので、版 3 のコードで開ける


def _make_version_2_db(path: Path, monkeypatch) -> None:
    """版 2 のコードで作った DB（URL を1件、取り込みの記録を1件持つ）を作る。"""
    with monkeypatch.context() as m:
        m.setattr(migration, "MIGRATIONS", migration.MIGRATIONS[:2])
        m.setattr(migration, "SCHEMA_VERSION", 2)
        store = SQLiteStateStore(path)
        store.add_url("jav", "https://example.com/v2")
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            "INSERT INTO url_imports (profile, imported_at, source_name, url_count) "
            "VALUES ('jav', 't', 'cheacker_url.json', 1)"
        )
        conn.commit()
    finally:
        conn.close()


def test_version_2_database_is_migrated_to_the_latest_version_keeping_data(tmp_path, monkeypatch):
    db = tmp_path / "state.db"
    _make_version_2_db(db, monkeypatch)
    assert _read(db, "PRAGMA user_version") == [(2,)]
    with pytest.raises(SchemaMigrationRequiredError):
        SQLiteStateStore(db)

    dry = migrate_database(db, dry_run=True, now=NOW)
    assert dry.applied == [f"版 {m.version}: {m.description}" for m in migration.MIGRATIONS[2:]]
    assert "profile_config" not in _tables(db)

    report = migrate_database(db, now=NOW)

    assert (report.from_version, report.to_version) == (2, SCHEMA_VERSION)
    assert report.min_compatible_version == LATEST_MARK
    assert report.backup_path is not None
    assert {"profile_config", "revision_sequence", "config_imports"} <= _tables(db)
    assert _read(db, "SELECT id, value FROM revision_sequence") == [(1, 0)]
    assert _read(db, "SELECT profile FROM url_imports") == [("jav",)]
    store = SQLiteStateStore(db)
    assert [r["url"] for r in store.list_urls("jav")] == ["https://example.com/v2"]


def test_version_2_code_refuses_the_migrated_database(tmp_path, monkeypatch):
    """互換の印が 3 なので、版 2 のコードに戻すと開かない（プロファイルの設定を読めず共通の設定で動くのを防ぐ）。"""
    db = tmp_path / "state.db"
    SQLiteStateStore(db)
    monkeypatch.setattr(migration, "MIGRATIONS", migration.MIGRATIONS[:2])
    monkeypatch.setattr(migration, "SCHEMA_VERSION", 2)

    with pytest.raises(SchemaIncompatibleError):
        SQLiteStateStore(db)


@pytest.fixture
def staged_migrations(monkeypatch):
    """今の最新の版の次に、互換の印を上げない版と、互換の印を上げる版を足した状態にする。"""
    latest = SCHEMA_VERSION
    steps = (
        *migration.MIGRATIONS,
        Migration(latest + 1, "urls に note 列を足す", LATEST_MARK, ("ALTER TABLE urls ADD COLUMN note TEXT",)),
        Migration(
            latest + 2,
            "互換でない変更",
            latest + 2,
            ("CREATE TABLE IF NOT EXISTS incompatible_change (id INTEGER PRIMARY KEY)",),
        ),
    )
    monkeypatch.setattr(migration, "MIGRATIONS", steps)
    monkeypatch.setattr(migration, "SCHEMA_VERSION", latest + 2)
    return steps


def test_compatibility_mark_rises_only_for_incompatible_changes_and_never_falls(tmp_path, staged_migrations):
    db = tmp_path / "state.db"
    _make_legacy_db(db)
    top = staged_migrations[-1].version

    report = migrate_database(db, now=NOW)

    assert report.applied == [f"版 {m.version}: {m.description}" for m in staged_migrations]
    assert report.min_compatible_version == top
    assert _read(db, "SELECT value FROM schema_meta WHERE key = 'min_compatible_version'") == [(str(top),)]

    # 印を下げる移行が続いても、印は下がらない（最後の1つ前の版へ戻して、もう一度流す）
    conn = sqlite3.connect(str(db))
    conn.execute(f"PRAGMA user_version = {top - 1}")
    conn.commit()
    conn.close()
    migrate_database(db, now=NOW)
    assert _read(db, "SELECT value FROM schema_meta WHERE key = 'min_compatible_version'") == [(str(top),)]


def test_compatible_step_keeps_mark_and_older_code_still_opens(tmp_path, monkeypatch):
    db = tmp_path / "state.db"
    SQLiteStateStore(db)  # 今の最新の版
    latest = SCHEMA_VERSION
    steps = (
        *migration.MIGRATIONS,
        Migration(latest + 1, "urls に note 列を足す", LATEST_MARK, ("ALTER TABLE urls ADD COLUMN note TEXT",)),
    )
    monkeypatch.setattr(migration, "MIGRATIONS", steps)
    monkeypatch.setattr(migration, "SCHEMA_VERSION", latest + 1)
    with pytest.raises(SchemaMigrationRequiredError):
        SQLiteStateStore(db)
    migrate_database(db, now=NOW)
    assert _read(db, "SELECT value FROM schema_meta WHERE key = 'min_compatible_version'") == [(str(LATEST_MARK),)]

    # 前の版のコードに戻しても、印が今の最新の版以下なので開ける
    monkeypatch.setattr(migration, "MIGRATIONS", steps[:-1])
    monkeypatch.setattr(migration, "SCHEMA_VERSION", latest)
    SQLiteStateStore(db)


def test_cli_dry_run_run_and_error_codes(tmp_path, capsys):
    db = tmp_path / "state.db"
    _make_legacy_db(db, running_jobs=1)
    # 実際の users/ を取り込まないよう、取り込み元は一時ディレクトリにする
    base = ["--base-dir", str(tmp_path)]

    assert migrate_cli_main(["--db", str(db), "--dry-run", *base]) == 0
    out = capsys.readouterr().out
    assert "ドライラン" in out and "--confirm-fail-running-jobs" in out
    assert _read(db, "PRAGMA user_version") == [(0,)]

    assert migrate_cli_main(["--db", str(db), *base]) == migration.EXIT_MIGRATION_BLOCKED
    assert "未終了のスキャンジョブ" in capsys.readouterr().err

    assert migrate_cli_main(["--db", str(db), "--confirm-fail-running-jobs", *base]) == 0
    out = capsys.readouterr().out
    assert "failed にしました" in out and "バックアップ" in out and "移行が完了しました" in out

    assert migrate_cli_main(["--db", str(db), *base]) == 0
    assert "移行は不要" in capsys.readouterr().out
    assert migrate_cli_main(["--db", str(tmp_path / "missing.db"), *base]) == 1


def _write_profile_url_file(base, profile, content):
    path = base / "users" / profile / "cheacker_url.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def test_cli_previews_and_imports_legacy_url_files_once_per_profile(tmp_path, capsys):
    db = tmp_path / "data" / "state.db"
    db.parent.mkdir()
    _make_legacy_db(db)
    good = _write_profile_url_file(tmp_path, "jav", '[{"url": "https://example.com/from-file", "result_vl": "h"}]')
    base = ["--base-dir", str(tmp_path)]

    # ドライラン: 取り込む予定を表示するだけで、ファイルも DB も変えない
    assert migrate_cli_main(["--db", str(db), "--dry-run", *base]) == 0
    out = capsys.readouterr().out
    assert "jav: 1 件" in out
    assert good.exists()
    assert "url_imports" not in _tables(db)

    assert migrate_cli_main(["--db", str(db), *base]) == 0
    out = capsys.readouterr().out
    assert "jav: 追加 1 件" in out and "cheacker_url.json.imported" in out
    assert not good.exists() and good.with_name("cheacker_url.json.imported").is_file()
    assert sorted(r[0] for r in _read(db, "SELECT url FROM urls")) == [
        "https://example.com/a",
        "https://example.com/from-file",
    ]

    # 取り込み済みのプロファイルは、ファイルがあっても読み飛ばす
    _write_profile_url_file(tmp_path, "jav", '[{"url": "https://example.com/again"}]')
    assert migrate_cli_main(["--db", str(db), *base]) == 0
    assert "取り込み済みのため、読み飛ばしました" in capsys.readouterr().out
    assert len(_read(db, "SELECT url FROM urls")) == 2


def test_cli_reports_unreadable_legacy_url_file_with_its_own_exit_code(tmp_path, capsys):
    db = tmp_path / "data" / "state.db"
    db.parent.mkdir()
    SQLiteStateStore(db)
    broken = _write_profile_url_file(tmp_path, "jav", "{broken")
    base = ["--base-dir", str(tmp_path)]

    # ドライランでも、読めないファイルがあれば、実行前に気づけるよう 81 で終わる
    assert migrate_cli_main(["--db", str(db), "--dry-run", *base]) == 81
    assert "jav: 読めません" in capsys.readouterr().out

    assert migrate_cli_main(["--db", str(db), *base]) == 81
    err = capsys.readouterr().err
    assert "jav: 取り込めません" in err and "スキャンできません" in err
    assert broken.exists()


def _write_profile_config_file(base, profile, content):
    path = base / "users" / profile / "config.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def test_cli_previews_and_imports_profile_config_files_once(tmp_path, capsys):
    db = tmp_path / "data" / "state.db"
    db.parent.mkdir()
    _make_legacy_db(db)
    good = _write_profile_config_file(tmp_path, "jav", "scan:\n  worker_threads: 4\nscreenshot:\n  temporary_dir: x\n")
    common = tmp_path / "users" / "config.yaml"
    common.write_text("notification:\n  type: email\n", encoding="utf-8")
    base = ["--base-dir", str(tmp_path)]

    # ドライラン: 予定を表示するだけで、ファイルも DB も変えない。共通の users/config.yaml は対象外
    assert migrate_cli_main(["--db", str(db), "--dry-run", *base]) == 0
    out = capsys.readouterr().out
    assert "jav: 節 scan, screenshot（ない節 notification は既定値で作る）" in out
    assert "temporary_dir" in out
    assert good.exists() and common.exists()
    assert "config_imports" not in _tables(db)

    assert migrate_cli_main(["--db", str(db), *base]) == 0
    out = capsys.readouterr().out
    assert "config.yaml の取り込み:" in out
    assert "jav: ファイルから scan, screenshot、既定値で notification、config.yaml.imported へ名前を変更" in out
    assert not good.exists() and good.with_name("config.yaml.imported").is_file()
    assert common.is_file()
    store = SQLiteStateStore(db)
    resolved = store.get_profile_config("jav", common)
    assert resolved.config["scan"] == {"worker_threads": 4}
    assert resolved.config["notification"] == {"type": "none", "notify_on_error": False}
    assert _read(db, "SELECT profile, source_name FROM config_imports") == [("jav", "config.yaml")]

    # 取り込み済みのプロファイルは、ファイルがあっても読まない
    _write_profile_config_file(tmp_path, "jav", "scan: [\n")
    assert migrate_cli_main(["--db", str(db), *base]) == 0
    assert "jav: 取り込み済みのため、読み飛ばしました" in capsys.readouterr().out


def test_cli_reports_unreadable_profile_config_with_exit_code_81(tmp_path, capsys):
    db = tmp_path / "data" / "state.db"
    db.parent.mkdir()
    SQLiteStateStore(db)
    broken = _write_profile_config_file(tmp_path, "jav", "- not\n- a mapping\n")
    good = _write_profile_config_file(tmp_path, "other", "")
    base = ["--base-dir", str(tmp_path)]

    assert migrate_cli_main(["--db", str(db), "--dry-run", *base]) == 81
    out = capsys.readouterr().out
    assert "jav: 読めません（最上位が辞書ではない）" in out
    assert "other: 節 なし" in out

    assert migrate_cli_main(["--db", str(db), *base]) == 81
    captured = capsys.readouterr()
    assert "jav: 取り込めません" in captured.err and "読めない config.yaml があります" in captured.err
    # 読めないファイルは名前も変えず記録もしない。読めるプロファイルは取り込む
    assert broken.is_file()
    assert _read(db, "SELECT profile FROM config_imports") == [("other",)]
    assert not good.exists()


def test_server_main_stops_with_migration_exit_code_for_legacy_database(tmp_path, monkeypatch, capsys):
    (tmp_path / "data").mkdir()
    _make_legacy_db(tmp_path / "data" / "web_cheacker.db")
    monkeypatch.setenv("WCM_AUTH_TOKEN", "test-token")

    with pytest.raises(SystemExit) as excinfo:
        server.main(["--base-dir", str(tmp_path)])

    assert excinfo.value.code == migration.EXIT_MIGRATION_REQUIRED
    assert "storage.migrate_cli" in capsys.readouterr().err


def _make_version_4_db(path: Path, monkeypatch, *, populate_relay: bool = False) -> None:
    """版 4 のコードで作った DB（relay_* テーブルを持つ）を作る。"""
    with monkeypatch.context() as m:
        m.setattr(migration, "MIGRATIONS", migration.MIGRATIONS[:4])
        m.setattr(migration, "SCHEMA_VERSION", 4)
        store = SQLiteStateStore(path)
        store.add_url("jav", "https://example.com/v4")
    if not populate_relay:
        return
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            "INSERT INTO relay_rooms (room_key, state_json, updated_at) "
            "VALUES ('room-1', '{\"controlSeq\":1}', '2026-12-01T00:00:00Z')"
        )
        conn.execute(
            "INSERT INTO relay_events (room_key, seq, payload_json, created_at) "
            "VALUES ('room-1', 1, '{\"type\":\"PING\"}', '2026-12-01T00:00:00Z')"
        )
        conn.execute(
            "INSERT INTO relay_control_responses (room_key, request_id, control_seq, expires_at) "
            "VALUES ('room-1', 'req-1', 1, 9000)"
        )
        conn.execute(
            "INSERT INTO relay_event_dedup (room_key, target_id, event_id, event_seq) "
            "VALUES ('room-1', 'web', 'ev-1', 1)"
        )
        conn.commit()
    finally:
        conn.close()


def test_version_5_drops_relay_tables_and_raises_the_mark_to_5():
    v5 = migration.MIGRATIONS[4]
    assert v5.version == 5 == SCHEMA_VERSION
    assert v5.min_compatible_version == 5 == LATEST_MARK
    joined = " ".join(v5.statements)
    for table in migration.RELAY_TABLES:
        assert f"DROP TABLE IF EXISTS {table}" in joined


def test_version_4_with_empty_relay_tables_migrates_without_confirmation(tmp_path, monkeypatch, capsys):
    db = tmp_path / "state.db"
    _make_version_4_db(db, monkeypatch, populate_relay=False)
    assert set(migration.RELAY_TABLES) <= _tables(db)

    base = ["--base-dir", str(tmp_path)]
    assert migrate_cli_main(["--db", str(db), "--dry-run", *base]) == 0
    out = capsys.readouterr().out
    assert "スキーマの版: 4 -> 5" in out
    assert "削除予定の relay の表（ADR-005 2.4）:" in out
    assert "relay_rooms: 0 件" in out
    assert "--confirm-drop-relay-tables" not in out

    report = migrate_database(db, now=NOW)
    assert (report.from_version, report.to_version) == (4, 5)
    assert report.min_compatible_version == 5
    assert report.dropped_relay_tables == list(migration.RELAY_TABLES)
    assert not (set(migration.RELAY_TABLES) & _tables(db))
    store = SQLiteStateStore(db)
    assert [r["url"] for r in store.list_urls("jav")] == ["https://example.com/v4"]


def test_version_4_with_non_empty_relay_tables_blocks_until_confirmed(tmp_path, monkeypatch, capsys):
    db = tmp_path / "state.db"
    _make_version_4_db(db, monkeypatch, populate_relay=True)
    before = db.read_bytes()
    base = ["--base-dir", str(tmp_path)]

    dry = migrate_database(db, dry_run=True, now=NOW)
    assert dry.blocked and dry.relay_blocked
    assert dry.relay_row_counts == {table: 1 for table in migration.RELAY_TABLES}
    assert db.read_bytes() == before

    assert migrate_cli_main(["--db", str(db), "--dry-run", *base]) == 0
    dry_out = capsys.readouterr().out
    assert "relay_rooms: 1 件" in dry_out
    assert "--confirm-drop-relay-tables" in dry_out

    with pytest.raises(MigrationBlockedError) as excinfo:
        migrate_database(db, now=NOW)
    assert excinfo.value.exit_code == migration.EXIT_MIGRATION_BLOCKED
    assert excinfo.value.relay_row_counts == {table: 1 for table in migration.RELAY_TABLES}
    assert _read(db, "PRAGMA user_version") == [(4,)]
    assert list(tmp_path.glob("*.bak-*")) == []

    assert migrate_cli_main(["--db", str(db), *base]) == migration.EXIT_MIGRATION_BLOCKED
    assert "--confirm-drop-relay-tables" in capsys.readouterr().err

    assert migrate_cli_main(["--db", str(db), "--confirm-drop-relay-tables", *base]) == 0
    ok_out = capsys.readouterr().out
    assert "不要になった relay の表を削除しました" in ok_out
    assert "移行が完了しました" in ok_out
    assert _read(db, "PRAGMA user_version") == [(5,)]
    assert not (set(migration.RELAY_TABLES) & _tables(db))
    assert [r["url"] for r in SQLiteStateStore(db).list_urls("jav")] == ["https://example.com/v4"]


def test_version_4_code_refuses_version_5_database(tmp_path, monkeypatch):
    """互換の印が 5 なので、relay を持つ版 4 のコードに戻すと開かない（ADR-005 2.4）。"""
    db = tmp_path / "state.db"
    SQLiteStateStore(db)
    monkeypatch.setattr(migration, "MIGRATIONS", migration.MIGRATIONS[:4])
    monkeypatch.setattr(migration, "SCHEMA_VERSION", 4)

    with pytest.raises(SchemaIncompatibleError):
        SQLiteStateStore(db)
