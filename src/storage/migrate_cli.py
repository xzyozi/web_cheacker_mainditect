"""DB スキーマの移行コマンド（ADR-005）。

実行例（プロジェクトのルートで、src を PYTHONPATH に含める）::

    python -m storage.migrate_cli --db data/web_cheacker.db --dry-run
    python -m storage.migrate_cli --db data/web_cheacker.db

実行の前に、Web API サーバーと OS の定期タスク（スキャン）を止めること。
管理用 CLI（ADR-004 の D-7）を作るときは、この処理を呼ぶ。
"""

from __future__ import annotations

import argparse
import sys

from .migration import MigrationReport, SchemaError, migrate_database

DEFAULT_DB_PATH = "data/web_cheacker.db"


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
    args = parser.parse_args(argv)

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
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
