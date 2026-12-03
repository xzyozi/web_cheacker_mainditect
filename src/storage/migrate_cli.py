"""DB スキーマの移行コマンド（ADR-005）。

実行例（プロジェクトのルートで、src を PYTHONPATH に含める）::

    python -m storage.migrate_cli --db data/web_cheacker.db --dry-run
    python -m storage.migrate_cli --db data/web_cheacker.db

実行の前に、Web API サーバーと OS の定期タスク（スキャン）を止めること。
移行のあと、`--base-dir` 配下の `users/<プロファイル>/cheacker_url.json` を、プロファイルごとに一度だけ DB へ取り込む
（取り込んだファイルは名前に `.imported` が付く）。ドライランでは、取り込む予定のファイルを表示するだけで変更しない。
管理用 CLI（ADR-004 の D-7）を作るときは、この処理を呼ぶ。
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from .migration import MigrationReport, SchemaError, migrate_database
from .sqlite_store import SQLiteStateStore, UrlFileUnreadableError, read_url_file_records

DEFAULT_DB_PATH = "data/web_cheacker.db"
URL_FILE_NAME = "cheacker_url.json"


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
        print(f"未終了のスキャンジョブ: {len(report.running_jobs)} 件")
        for job in report.running_jobs:
            print(f"  - {job['id']}（{job['profile']}、{job['status']}、開始 {job['started_at']}）")
    if report.blocked:
        print(
            "このまま実行すると、未終了のジョブがあるため止まります。"
            "確かめたうえで --confirm-fail-running-jobs を付けてください。"
        )
    if report.dry_run:
        return
    if report.failed_jobs:
        print(f"未終了のジョブ {report.failed_jobs} 件を failed にしました。")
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Web更新チェッカーの DB スキーマを最新へ移行する")
    parser.add_argument("--db", default=DEFAULT_DB_PATH, help=f"DB のパス（既定: {DEFAULT_DB_PATH}）")
    parser.add_argument(
        "--dry-run", action="store_true", help="行う内容だけを表示し、DB・バックアップ・ファイルを変更しない"
    )
    parser.add_argument(
        "--confirm-fail-running-jobs",
        action="store_true",
        help="未終了のスキャンジョブが動いていないことを確かめたうえで、failed にして移行する",
    )
    parser.add_argument(
        "--base-dir",
        default=".",
        help="プロジェクトのルート。この下の users/<プロファイル>/cheacker_url.json を取り込む（既定: .）",
    )
    args = parser.parse_args(argv)
    base_dir = Path(args.base_dir)

    try:
        report = migrate_database(
            args.db,
            dry_run=args.dry_run,
            confirm_fail_running_jobs=args.confirm_fail_running_jobs,
        )
    except FileNotFoundError as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return 1
    except SchemaError as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return exc.exit_code
    _print_report(report)

    if args.dry_run:
        readable = _preview_url_files(base_dir)
    else:
        print("cheacker_url.json の取り込み:")
        try:
            readable = _import_url_files(SQLiteStateStore(args.db), base_dir)
        except SchemaError as exc:
            print(f"エラー: {exc}", file=sys.stderr)
            return exc.exit_code
    if not readable:
        print(
            "読めない cheacker_url.json があります。直すか消すまで、そのプロファイルはスキャンできません。",
            file=sys.stderr,
        )
        return UrlFileUnreadableError.exit_code
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
