"""DB スキーマの移行コマンド（ADR-005）。

実行例（プロジェクトのルートで、src を PYTHONPATH に含める）::

    python -m storage.migrate_cli --db data/web_cheacker.db --dry-run
    python -m storage.migrate_cli --db data/web_cheacker.db

実行の前に、Web API サーバーと OS の定期タスク（スキャン）を止めること。
移行のあと、`--base-dir` 配下の `users/<プロファイル>/cheacker_url.json` と `users/<プロファイル>/config.yaml` を、
プロファイルごとに一度だけ DB へ取り込む（取り込んだファイルは名前に `.imported` が付く。共通の `users/config.yaml` は
取り込まない）。ドライランでは、取り込む予定のファイルを表示するだけで変更しない。
管理用 CLI（``storage.admin_cli`` の ``migrate``、ADR-004 の D-7）は、この処理を引数ごと呼ぶ。
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from .app_config import allowed_sections, is_valid_profile_name
from .migration import MigrationReport, SchemaError, migrate_database
from .sqlite_store import (
    ConfigFileUnreadableError,
    SQLiteStateStore,
    UrlFileUnreadableError,
    read_config_file,
    read_url_file_records,
)

DEFAULT_DB_PATH = "data/web_cheacker.db"
URL_FILE_NAME = "cheacker_url.json"
CONFIG_FILE_NAME = "config.yaml"


def _print_report(report: MigrationReport) -> None:
    mode = "ドライラン（何も変更しません）" if report.dry_run else "実行"
    print(f"データベース: {report.db_path}")
    print(f"モード: {mode}")
    if report.up_to_date:
        print(f"スキーマの版は {report.to_version} で、移行は不要です。")
        return
    if report.created:
        print(f"中身のない DB のため、最新のスキーマ（版 {report.to_version}）で作ります。")
    else:
        print(f"スキーマの版: {report.from_version} -> {report.to_version}")
    for line in report.applied:
        print(f"  - {line}")
    if report.running_jobs:
        duplicate = report.running_jobs_kind == "duplicate"
        label = "同じプロファイルで重なっている未終了のスキャンジョブ" if duplicate else "未終了のスキャンジョブ"
        print(f"{label}: {len(report.running_jobs)} 件")
        for job in report.running_jobs:
            print(f"  - {job['id']}（{job['profile']}、{job['status']}、開始 {job['started_at']}）")
        if duplicate:
            print("  （確認のうえで進めると、プロファイルごとに最も新しい1件を残し、古いジョブを failed にします）")
    if report.relay_row_counts:
        print("削除予定の relay の表（ADR-005 2.4）:")
        for table, count in report.relay_row_counts.items():
            print(f"  - {table}: {count} 件")
    if report.blocked:
        reasons: list[str] = []
        if report.jobs_blocked:
            reasons.append("未終了のジョブがある場合は --confirm-fail-running-jobs")
        if report.relay_blocked:
            reasons.append("relay の表に行が残っている場合は --confirm-drop-relay-tables")
        print(
            "このまま実行すると、運用者の確認が必要なため止まります。"
            + (" / ".join(reasons) if reasons else "確認フラグ")
            + " を付けてください。"
        )
    if report.dry_run:
        return
    if report.failed_jobs:
        print(f"未終了のジョブ {report.failed_jobs} 件を failed にしました。")
    if report.dropped_relay_tables:
        print(f"不要になった relay の表を削除しました: {', '.join(report.dropped_relay_tables)}")
    if report.backup_path is not None:
        print(f"バックアップ: {report.backup_path}（DB と同じく Git の管理外に置くこと）")
    print("移行が完了しました。")


def _url_files(base_dir: Path) -> list[tuple[str, Path]]:
    users_dir = base_dir / "users"
    if not users_dir.is_dir():
        return []
    return [
        (entry.name, entry / URL_FILE_NAME)
        for entry in sorted(users_dir.iterdir(), key=lambda p: p.name)
        if entry.is_dir() and (entry / URL_FILE_NAME).is_file()
    ]


def _preview_url_files(base_dir: Path) -> bool:
    """ドライラン: 取り込む予定のファイルを表示する。読めないファイルがあれば False。"""
    files = _url_files(base_dir)
    if not files:
        print("取り込む cheacker_url.json はありません。")
        return True
    all_readable = True
    print("取り込む予定の cheacker_url.json（DB に取り込み済みのプロファイルは、実行時に読み飛ばします）:")
    for profile, path in files:
        try:
            records, skipped = read_url_file_records(path)
        except UrlFileUnreadableError as exc:
            all_readable = False
            print(f"  - {profile}: 読めません（{exc.reason}）")
        else:
            print(
                f"  - {profile}: {len(records)} 件" + (f"（オブジェクトでない {skipped} 件は無視）" if skipped else "")
            )
    return all_readable


def _import_url_files(store: SQLiteStateStore, base_dir: Path) -> bool:
    """旧 cheacker_url.json を、プロファイルごとに一度だけ取り込む。読めないファイルがあれば False。"""
    all_readable = True
    for profile, path in _url_files(base_dir):
        try:
            result = store.import_url_file_once(profile, path)
        except UrlFileUnreadableError as exc:
            all_readable = False
            print(f"  - {profile}: 取り込めません。{exc}", file=sys.stderr)
            continue
        if result.status == "already_imported":
            print(f"  - {profile}: 取り込み済みのため、読み飛ばしました。")
        elif result.status == "imported":
            renamed = (
                f"、{result.renamed_to.name} へ名前を変更"
                if result.renamed_to
                else "、名前の変更に失敗（取り込みは有効）"
            )
            print(
                f"  - {profile}: 追加 {result.inserted} 件、更新 {result.updated} 件、DB を残した {result.kept} 件、"
                f"無視 {result.skipped_invalid} 件{renamed}"
            )
    return all_readable


def _config_files(base_dir: Path) -> list[tuple[str, Path]]:
    """``users/<プロファイル>/config.yaml`` の一覧（共通の ``users/config.yaml`` と、不正なプロファイル名は除く）。"""
    users_dir = base_dir / "users"
    if not users_dir.is_dir():
        return []
    return [
        (entry.name, entry / CONFIG_FILE_NAME)
        for entry in sorted(users_dir.iterdir(), key=lambda p: p.name)
        if entry.is_dir() and is_valid_profile_name(entry.name) and (entry / CONFIG_FILE_NAME).is_file()
    ]


def _preview_config_files(base_dir: Path) -> bool:
    """ドライラン: 取り込む予定の config.yaml を表示する。読めないファイルがあれば False。"""
    files = _config_files(base_dir)
    if not files:
        print("取り込む config.yaml はありません。")
        return True
    all_readable = True
    print("取り込む予定の config.yaml（DB に取り込み済みのプロファイルは、実行時に読み飛ばします）:")
    for profile, path in files:
        try:
            sections, warnings = read_config_file(path)
        except ConfigFileUnreadableError as exc:
            all_readable = False
            print(f"  - {profile}: 読めません（{exc.reason}）")
            continue
        missing = [name for name in allowed_sections() if name not in sections]
        line = f"  - {profile}: 節 {', '.join(sections) or 'なし'}"
        if missing:
            line += f"（ない節 {', '.join(missing)} は既定値で作る）"
        print(line)
        for message in warnings:
            print(f"      警告: {message}")
    return all_readable


def _import_config_files(store: SQLiteStateStore, base_dir: Path) -> bool:
    """プロファイルの config.yaml を、プロファイルごとに一度だけ取り込む。読めないファイルがあれば False。"""
    all_readable = True
    for profile, path in _config_files(base_dir):
        try:
            result = store.import_config_file_once(profile, path)
        except ConfigFileUnreadableError as exc:
            all_readable = False
            print(f"  - {profile}: 取り込めません。{exc}", file=sys.stderr)
            continue
        if result.status == "already_imported":
            print(f"  - {profile}: 取り込み済みのため、読み飛ばしました（ファイルは読んでいません）。")
        elif result.status == "imported":
            renamed = (
                f"、{result.renamed_to.name} へ名前を変更"
                if result.renamed_to
                else "、名前の変更に失敗（取り込みは有効）"
            )
            kept = f"、DB の行を残した節 {', '.join(result.kept_existing)}" if result.kept_existing else ""
            print(
                f"  - {profile}: ファイルから {', '.join(result.from_file) or 'なし'}、"
                f"既定値で {', '.join(result.defaulted) or 'なし'}{kept}{renamed}"
            )
            for message in result.warnings:
                print(f"      警告: {message}")
    return all_readable


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Web更新チェッカーの DB スキーマを最新へ移行する")
    parser.add_argument("--db", default=DEFAULT_DB_PATH, help=f"DB のパス（既定: {DEFAULT_DB_PATH}）")
    parser.add_argument(
        "--dry-run", action="store_true", help="行う内容だけを表示し、DB・バックアップ・ファイルを変更しない"
    )
    parser.add_argument(
        "--confirm-fail-running-jobs",
        action="store_true",
        help="未終了のスキャンジョブが動いていないことを確かめたうえで、failed にして移行する"
        "（版 0 の DB は未終了のすべて、版 1〜3 の DB は同じプロファイルで重なっている古い分）",
    )
    parser.add_argument(
        "--confirm-drop-relay-tables",
        action="store_true",
        help="relay の4つの表に行が残っていても削除することを確かめたうえで移行する",
    )
    parser.add_argument(
        "--base-dir",
        default=".",
        help="プロジェクトのルート。この下の users/<プロファイル>/ の cheacker_url.json と config.yaml を取り込む"
        "（既定: .）",
    )
    args = parser.parse_args(argv)
    base_dir = Path(args.base_dir)

    try:
        report = migrate_database(
            args.db,
            dry_run=args.dry_run,
            confirm_fail_running_jobs=args.confirm_fail_running_jobs,
            confirm_drop_relay_tables=args.confirm_drop_relay_tables,
        )
    except FileNotFoundError as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return 1
    except SchemaError as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return exc.exit_code
    _print_report(report)

    if args.dry_run:
        urls_readable = _preview_url_files(base_dir)
        configs_readable = _preview_config_files(base_dir)
    else:
        try:
            store = SQLiteStateStore(args.db)
            print("cheacker_url.json の取り込み:")
            urls_readable = _import_url_files(store, base_dir)
            print("config.yaml の取り込み:")
            configs_readable = _import_config_files(store, base_dir)
        except SchemaError as exc:
            print(f"エラー: {exc}", file=sys.stderr)
            return exc.exit_code
    if not urls_readable:
        print(
            "読めない cheacker_url.json があります。直すか消すまで、そのプロファイルはスキャンできません。",
            file=sys.stderr,
        )
    if not configs_readable:
        print(
            "読めない config.yaml があります。直すか消すまで、そのプロファイルはスキャンできません。",
            file=sys.stderr,
        )
    if not (urls_readable and configs_readable):
        return UrlFileUnreadableError.exit_code
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
