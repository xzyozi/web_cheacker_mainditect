"""管理用の CLI（ADR-004 2.4、#117 D-7）。Web API なしで、URL・設定・ジョブ・DB の移行・書き出しと取り込み直しを扱う。

スキャンの CLI（``src/web-cheackerV3.py``）とは別の入口である。``User`` は使わない（ディレクトリを作るため）。
データの読み書きは、すべて ``SQLiteStateStore`` を通す。

実行例（プロジェクトのルートで、src を PYTHONPATH に含める。``scripts/admin.sh`` / ``scripts/admin.bat`` が行う）::

    python -m storage.admin_cli url list --profile my_profile
    python -m storage.admin_cli config set --profile my_profile scan.worker_threads=4
    python -m storage.admin_cli export --profile my_profile ./export_dir

プロファイル名は、``--profile``（``-p``）で明示する。DB は ``--db``、環境変数 ``WCM_DB_PATH``、
``<--base-dir>/data/web_cheacker.db`` の順に選ぶ。``users/`` の場所は ``--base-dir``（既定 ``.``）で決める。

終了コード（一覧は ``exit_codes.py``）: 0 成功、1 DB の操作の失敗・移行のコマンドの失敗、2 引数の誤り（argparse）、
78〜80 スキーマ、81 読めない取り込み元ファイル、82 実行中のジョブがある、84 入力の検査に合わない、
85 対象が見つからない、86 状態のため断った、87 確認で承認されなかった。
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from typing import Any

import yaml

from . import migrate_cli
from .app_config import (
    ConfigValidationError,
    InvalidProfileError,
    allowed_sections,
    default_section,
    load_schema,
    validate_profile_name,
)
from .exit_codes import (
    EXIT_ADMIN_ABORTED,
    EXIT_ADMIN_INVALID_INPUT,
    EXIT_ADMIN_NOT_FOUND,
    EXIT_ADMIN_REFUSED,
    EXIT_SCAN_ALREADY_RUNNING,
    EXIT_URL_FILE_UNREADABLE,
)
from .migration import SchemaError, backup_database
from .sqlite_store import (
    ConfigFileUnreadableError,
    DuplicateUrlError,
    InvalidUrlError,
    ScanAlreadyRunningError,
    SQLiteStateStore,
    UrlFileUnreadableError,
    read_config_file,
    read_url_file_records,
    validate_http_url,
)

DEFAULT_DB_RELATIVE_PATH = Path("data") / "web_cheacker.db"
URL_FILE_NAME = migrate_cli.URL_FILE_NAME
CONFIG_FILE_NAME = migrate_cli.CONFIG_FILE_NAME
IMPORTED_SUFFIX = ".imported"

# 書き出す cheacker_url.json の各要素の項目（前の版が読む形。WCM-DS-001 §2.1）
URL_EXPORT_FIELDS = (
    "url",
    "run_code",
    "result_vl",
    "updated_datetime",
    "full_scan_datetime",
    "css_selector_list",
    "web_page_type",
    "image_filename",
)


class AdminError(Exception):
    """管理用 CLI が、メッセージと終了コードを決めて止まるときに送出する。"""

    def __init__(self, message: str, exit_code: int) -> None:
        self.exit_code = exit_code
        super().__init__(message)


@dataclass(frozen=True)
class _Context:
    """全サブコマンドで共通の、DB と ``users/`` の場所。"""

    db_path: Path
    base_dir: Path

    @property
    def users_dir(self) -> Path:
        return self.base_dir / "users"

    @property
    def common_config_path(self) -> Path:
        return self.users_dir / CONFIG_FILE_NAME

    def profile_dir(self, profile: str) -> Path:
        return self.users_dir / profile


_Handler = Callable[[argparse.Namespace, _Context], int]


# ----------------------------------------------------------------------
# 共通の補助
# ----------------------------------------------------------------------


def _profile_name(args: argparse.Namespace) -> str:
    return validate_profile_name(args.profile)


def _open_store(ctx: _Context) -> SQLiteStateStore:
    """ストアを開く（古い DB は ``SchemaError``）。DB がなければ、ほかの入口と同じく作り、知らせる。"""
    existed = ctx.db_path.exists()
    store = SQLiteStateStore(ctx.db_path)
    if not existed:
        print(f"注意: DB '{ctx.db_path}' がなかったため、新しく作りました。", file=sys.stderr)
    return store


def _require_profile_dir(ctx: _Context, profile: str) -> Path:
    """プロファイルのディレクトリがあることを確かめる（Web API の 404 `profile_not_found` に当たる）。"""
    profile_dir = ctx.profile_dir(profile)
    if not profile_dir.is_dir():
        raise AdminError(
            f"プロファイル '{profile}' のディレクトリ '{profile_dir}' がありません。"
            "プロファイル名を確かめるか、ディレクトリを作ってください。",
            EXIT_ADMIN_NOT_FOUND,
        )
    return profile_dir


def _import_legacy_files(store: SQLiteStateStore, profile: str, profile_dir: Path) -> None:
    """旧ファイルを、プロファイルごとに一度だけ取り込む（Web API と同じ。読めなければ終了コード 81）。"""
    store.import_url_file_once(profile, profile_dir / URL_FILE_NAME)
    store.import_config_file_once(profile, profile_dir / CONFIG_FILE_NAME)


def _confirm(question: str, assume_yes: bool) -> bool:
    """確認のプロンプト。``--yes`` なら聞かない。入力がない（EOF）ときは承認しない。"""
    if assume_yes:
        return True
    try:
        answer = input(f"{question} [y/N]: ")
    except EOFError:
        return False
    return answer.strip().lower() in ("y", "yes")


def _aborted() -> int:
    print("中止しました。何も変更していません。", file=sys.stderr)
    return EXIT_ADMIN_ABORTED


def _effective_section(section: str, value: dict[str, Any]) -> dict[str, Any]:
    """節の有効な値。一元定義の既定値を、解決した値で上書きする（定義にない項目は含めない）。"""
    schema = load_schema()[section]
    effective = default_section(section)
    effective.update({key: item for key, item in value.items() if key in schema})
    return effective


def _format_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _check_section_name(section: str | None) -> list[str]:
    allowed = allowed_sections()
    if section is None:
        return list(allowed)
    if section not in allowed:
        raise AdminError(
            f"節 '{section}' は許可していません（許可する節: {', '.join(allowed)}）。", EXIT_ADMIN_INVALID_INPUT
        )
    return [section]


def _write_text_lf(target: Path, content: str) -> None:
    """一時ファイルを同じディレクトリに作り、LF 改行・UTF-8 で書いて、原子的に置き換える。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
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


def _mark_imported(path: Path) -> Path | None:
    """取り込んだファイルの名前に ``.imported`` を付ける。同名があれば上書きする。失敗しても取り込みは有効。"""
    target = path.with_name(f"{path.name}{IMPORTED_SUFFIX}")
    try:
        os.replace(path, target)
    except OSError as exc:
        print(
            f"警告: '{path.name}' の名前を変えられませんでした（{type(exc).__name__}）。手で変えてください。",
            file=sys.stderr,
        )
        return None
    return target


# ----------------------------------------------------------------------
# url
# ----------------------------------------------------------------------


def _cmd_url_list(args: argparse.Namespace, ctx: _Context) -> int:
    profile = _profile_name(args)
    profile_dir = _require_profile_dir(ctx, profile)
    store = _open_store(ctx)
    _import_legacy_files(store, profile, profile_dir)
    urls = store.list_urls(profile)
    if args.json:
        print(json.dumps(urls, ensure_ascii=False, indent=2))
    elif not urls:
        print("URL は登録されていません。")
    else:
        for row in urls:
            print(f"{row['id']}\t{row['url']}\t{row['run_code'] or '-'}")
    return 0


def _cmd_url_add(args: argparse.Namespace, ctx: _Context) -> int:
    profile = _profile_name(args)
    profile_dir = _require_profile_dir(ctx, profile)
    store = _open_store(ctx)
    _import_legacy_files(store, profile, profile_dir)
    row = store.add_url(profile, args.url)
    print(f"追加しました: {row['url']}（id {row['id']}）")
    return 0


def _cmd_url_delete(args: argparse.Namespace, ctx: _Context) -> int:
    profile = _profile_name(args)
    profile_dir = _require_profile_dir(ctx, profile)
    store = _open_store(ctx)
    _import_legacy_files(store, profile, profile_dir)
    url = args.url.strip()
    if not store.delete_url(profile, url):
        raise AdminError(f"URL が登録されていません: {url}", EXIT_ADMIN_NOT_FOUND)
    print(f"削除しました: {url}")
    return 0


# ----------------------------------------------------------------------
# config
# ----------------------------------------------------------------------


def _cmd_config_show(args: argparse.Namespace, ctx: _Context) -> int:
    profile = _profile_name(args)
    sections = _check_section_name(args.section)
    profile_dir = _require_profile_dir(ctx, profile)
    store = _open_store(ctx)
    _import_legacy_files(store, profile, profile_dir)
    resolved = store.get_profile_config(profile, ctx.common_config_path)
    shown: dict[str, dict[str, Any]] = {
        name: {
            "source": resolved.sections[name].source,
            "revision": resolved.sections[name].revision,
            "value": _effective_section(name, resolved.sections[name].value),
        }
        for name in sections
    }
    if args.json:
        print(json.dumps({"profile": profile, "sections": shown}, ensure_ascii=False, indent=2))
        return 0
    for name, state in shown.items():
        revision = state["revision"] if state["revision"] is not None else "なし"
        print(f"[{name}] 出どころ: {state['source']}、版番号: {revision}")
        for key, item in state["value"].items():
            print(f"  {key}: {_format_value(item)}")
    return 0


def _parse_config_value(section: str, key: str, raw: str) -> Any:
    """``config set`` の値を、一元定義の型に読む。型に合わなければ ``ConfigValidationError``。"""
    schema = load_schema()
    if section not in schema:
        raise ConfigValidationError([f"{section} is not an allowed section."])
    spec = schema[section].get(key)
    if spec is None:
        raise ConfigValidationError([f"{section}.{key} is not an allowed item."])
    name = f"{section}.{key}"
    if spec.type == "boolean":
        lowered = raw.strip().lower()
        if lowered not in ("true", "false"):
            raise ConfigValidationError([f"{name} must be a boolean (true or false)."])
        return lowered == "true"
    if spec.type == "integer":
        try:
            return int(raw.strip())
        except ValueError:
            raise ConfigValidationError([f"{name} must be an integer."]) from None
    if spec.type == "number":
        text = raw.strip()
        try:
            return int(text)
        except ValueError:
            pass
        try:
            return float(text)
        except ValueError:
            raise ConfigValidationError([f"{name} must be a number."]) from None
    return raw


def _parse_config_assignments(assignments: Sequence[str]) -> dict[str, dict[str, Any]]:
    """``節.項目=値`` の並びを ``{節: {項目: 値}}`` にする。形式の誤りと同じ項目の重複は ``ConfigValidationError``。"""
    updates: dict[str, dict[str, Any]] = {}
    errors: list[str] = []
    for assignment in assignments:
        target, separator, raw = assignment.partition("=")
        section, dot, key = target.partition(".")
        if not separator or not dot or not section or not key:
            errors.append(f"'{assignment}' は <節>.<項目>=<値> の形式ではありません。")
            continue
        if key in updates.get(section, {}):
            errors.append(f"{section}.{key} が重複しています。")
            continue
        try:
            updates.setdefault(section, {})[key] = _parse_config_value(section, key, raw)
        except ConfigValidationError as exc:
            errors.extend(exc.errors)
    if errors:
        raise ConfigValidationError(errors)
    return updates


def _cmd_config_set(args: argparse.Namespace, ctx: _Context) -> int:
    profile = _profile_name(args)
    updates = _parse_config_assignments(args.assignments)
    profile_dir = _require_profile_dir(ctx, profile)
    store = _open_store(ctx)
    _import_legacy_files(store, profile, profile_dir)
    resolved = store.update_config_items(profile, updates, ctx.common_config_path)
    for section, items in updates.items():
        revision = resolved.sections[section].revision
        print(f"[{section}] 版番号: {revision}")
        for key, item in items.items():
            print(f"  {key} = {_format_value(item)}")
    return 0


def _cmd_config_reset(args: argparse.Namespace, ctx: _Context) -> int:
    profile = _profile_name(args)
    sections = _check_section_name(args.section)
    profile_dir = _require_profile_dir(ctx, profile)
    store = _open_store(ctx)
    _import_legacy_files(store, profile, profile_dir)
    reset, _resolved = store.reset_config_sections(profile, sections, ctx.common_config_path)
    if reset:
        print(f"共通の設定（users/config.yaml、なければ既定値）へ戻しました: {', '.join(reset)}")
    else:
        print("変更はありません（対象の節は、すでに共通の設定を使っています）。")
    return 0


# ----------------------------------------------------------------------
# profile delete-data
# ----------------------------------------------------------------------


def _cmd_profile_delete_data(args: argparse.Namespace, ctx: _Context) -> int:
    profile = _profile_name(args)
    store = _open_store(ctx)
    summary = store.count_profile_data(profile)
    if summary.urls == 0 and summary.jobs == 0 and summary.config_sections == 0:
        print(f"プロファイル '{profile}' の DB のデータはありません。")
        return 0
    print(
        f"プロファイル '{profile}' の DB のデータを削除します: URL {summary.urls} 件、"
        f"ジョブの履歴 {summary.jobs} 件、設定の節 {summary.config_sections} 件（共通の設定へ戻す）。"
    )
    print("実行中のジョブがあるときは、何も変えずに断ります。設定の版番号は戻さず、新しい番号を振ります。")
    profile_dir = ctx.profile_dir(profile)
    leftovers = [name for name in (URL_FILE_NAME, CONFIG_FILE_NAME) if (profile_dir / name).is_file()]
    if leftovers:
        print(
            f"警告: '{profile_dir}' に {', '.join(leftovers)} が残っています。まだ取り込んでいないファイルは、"
            "次にそのプロファイルを使うときに取り込まれます。",
            file=sys.stderr,
        )
    if not _confirm("削除しますか?", args.yes):
        return _aborted()
    deleted = store.delete_profile_data(profile)
    print(
        f"削除しました: URL {deleted.urls} 件、ジョブの履歴 {deleted.jobs} 件、"
        f"設定の節 {deleted.config_sections} 件（値を空にして、新しい版番号を振りました）。"
    )
    return 0


# ----------------------------------------------------------------------
# job
# ----------------------------------------------------------------------


def _cmd_job_list(args: argparse.Namespace, ctx: _Context) -> int:
    profile = validate_profile_name(args.profile) if args.profile is not None else None
    store = _open_store(ctx)
    jobs = store.list_jobs(profile, limit=args.limit)
    if not jobs:
        print("ジョブはありません。")
    for job in jobs:
        print(f"{job['id']}\t{job['profile']}\t{job['status']}\t{job['trigger_source']}\t{job['started_at']}")
    return 0


def _cmd_job_cancel(args: argparse.Namespace, ctx: _Context) -> int:
    store = _open_store(ctx)
    job = store.get_job(args.job_id)
    if job is None:
        raise AdminError(f"ジョブが見つかりません: {args.job_id}", EXIT_ADMIN_NOT_FOUND)
    if not store.cancel_job(args.job_id):
        raise AdminError(
            f"ジョブ {args.job_id} はすでに終了しています（状態: {job['status']}）。何も変更していません。",
            EXIT_ADMIN_NOT_FOUND,
        )
    print(
        f"ジョブ {args.job_id}（プロファイル {job['profile']}）を取り消しました。"
        "スキャンのプロセスは、次の時刻の更新（最大30秒後）で気づき、結果を保存せずに終了コード 83 で終わります。"
    )
    return 0


# ----------------------------------------------------------------------
# migrate
# ----------------------------------------------------------------------


def _has_flag(args: Sequence[str], name: str) -> bool:
    return any(arg == name or arg.startswith(f"{name}=") for arg in args)


def _cmd_migrate(args: argparse.Namespace, ctx: _Context) -> int:
    """``storage.migrate_cli`` を呼ぶ。引数はそのまま渡し、``--db`` と ``--base-dir`` がなければ補う。"""
    passthrough = list(args.migrate_args)
    if passthrough[:1] == ["--"]:
        passthrough = passthrough[1:]
    extra: list[str] = []
    if not _has_flag(passthrough, "--db"):
        extra += ["--db", str(ctx.db_path)]
    if not _has_flag(passthrough, "--base-dir"):
        extra += ["--base-dir", str(ctx.base_dir)]
    return migrate_cli.main([*extra, *passthrough])


# ----------------------------------------------------------------------
# export / import
# ----------------------------------------------------------------------


def _cmd_export(args: argparse.Namespace, ctx: _Context) -> int:
    """前の版へ戻すために、``cheacker_url.json`` と、効いている値をすべての節に書いた ``config.yaml`` を書き出す。"""
    profile = _profile_name(args)
    profile_dir = ctx.profile_dir(profile)
    pending = [name for name in (URL_FILE_NAME, CONFIG_FILE_NAME) if (profile_dir / name).is_file()]
    if pending:
        raise AdminError(
            f"プロファイルのディレクトリ '{profile_dir}' に、取り込んでいない {', '.join(pending)} が残っています。"
            "DB の内容と食い違うため、書き出しを断ります。残したいファイルは import で取り込み、"
            "不要なら名前を変える（例: .imported を付ける）か削除してから、もう一度実行してください。",
            EXIT_ADMIN_REFUSED,
        )
    out_dir = Path(args.output_dir)
    targets = [out_dir / URL_FILE_NAME, out_dir / CONFIG_FILE_NAME]
    existing = [path.name for path in targets if path.exists()]
    if existing and not args.force:
        raise AdminError(
            f"書き出し先 '{out_dir}' に {', '.join(existing)} があります。"
            "別のディレクトリを指定するか、--force で上書きしてください。",
            EXIT_ADMIN_REFUSED,
        )

    store = _open_store(ctx)
    urls = store.list_urls(profile)
    resolved = store.get_profile_config(profile, ctx.common_config_path)
    url_records = [{field: row[field] for field in URL_EXPORT_FIELDS} for row in urls]
    config = {name: _effective_section(name, resolved.sections[name].value) for name in allowed_sections()}

    _write_text_lf(targets[0], json.dumps(url_records, ensure_ascii=False, indent=2) + "\n")
    _write_text_lf(targets[1], yaml.safe_dump(config, allow_unicode=True, sort_keys=False, default_flow_style=False))
    print(f"書き出しました: {targets[0]}（URL {len(url_records)} 件）")
    print(f"書き出しました: {targets[1]}（節: {', '.join(config)}）")
    print(
        f"前の版へ戻すときは、この2つのファイルを '{profile_dir}' へコピーしてから戻してください。"
        "新しい版へ戻ってくるときは、新しい版を動かす前に import で取り込み直してください。"
    )
    return 0


def _cmd_import(args: argparse.Namespace, ctx: _Context) -> int:
    """プロファイルのディレクトリのファイルで、プロファイルの DB のデータを置き換える（取り込み直し）。"""
    profile = _profile_name(args)
    profile_dir = _require_profile_dir(ctx, profile)
    url_path = profile_dir / URL_FILE_NAME
    config_path = profile_dir / CONFIG_FILE_NAME

    url_records: list[dict[str, Any]] | None = None
    skipped_non_object = 0
    if url_path.is_file():
        url_records, skipped_non_object = read_url_file_records(url_path)
    config_sections: dict[str, dict[str, Any]] | None = None
    config_warnings: list[str] = []
    if config_path.is_file():
        config_sections, config_warnings = read_config_file(config_path)
    if url_records is None and config_sections is None:
        raise AdminError(
            f"取り込むファイルがありません（'{profile_dir}' の {URL_FILE_NAME}、{CONFIG_FILE_NAME}）。",
            EXIT_ADMIN_NOT_FOUND,
        )

    store = _open_store(ctx)
    current = store.count_profile_data(profile)
    print(f"プロファイル '{profile}' の DB のデータを、ファイルの内容で置き換えます。")
    print(f"  今の DB: URL {current.urls} 件、設定の節 {current.config_sections} 件")
    if url_records is not None:
        valid: set[str] = set()
        for item in url_records:
            try:
                valid.add(validate_http_url(item.get("url", "")))
            except InvalidUrlError:
                continue
        ignored = len(url_records) + skipped_non_object - len(valid)
        print(
            f"  取り込む {URL_FILE_NAME}: URL {len(valid)} 件（無効・重複で無視 {ignored} 件）。"
            "今の URL はすべて消えます"
        )
    else:
        print(f"  {URL_FILE_NAME} はないため、URL は変えません")
    if config_sections is not None:
        defaulted = [name for name in allowed_sections() if name not in config_sections]
        print(
            f"  取り込む {CONFIG_FILE_NAME}: 節 {', '.join(config_sections) or 'なし'}"
            + (f"（ない節 {', '.join(defaulted)} は既定値で作る）" if defaulted else "")
        )
    else:
        print(f"  {CONFIG_FILE_NAME} はないため、設定は変えません")
    for message in config_warnings:
        print(f"    警告: {message}")
    print("置き換える前に、DB のバックアップを取ります。設定の版番号は戻さず、新しい番号を振ります。")
    if not _confirm("置き換えますか?", args.yes):
        return _aborted()

    backups: list[Path] = []

    def _backup() -> None:
        backups.append(backup_database(store.db_path, datetime.now(timezone.utc)))

    result = store.replace_profile_data(
        profile,
        url_records=url_records,
        url_source_name=URL_FILE_NAME,
        config_sections=config_sections,
        config_source_name=CONFIG_FILE_NAME,
        before_write=_backup,
    )
    print(f"バックアップ: {backups[0]}（DB と同じく Git の管理外に置くこと）")
    if url_records is not None:
        print(
            f"URL: {result.urls_deleted} 件を消し、{result.urls_inserted} 件を取り込みました"
            f"（無視 {result.urls_skipped + skipped_non_object} 件）。"
        )
        _mark_imported(url_path)
    if config_sections is not None:
        resolved = store.get_profile_config(profile, ctx.common_config_path)
        revisions = ", ".join(f"{name}={resolved.sections[name].revision}" for name in allowed_sections())
        print(f"設定: {result.config_sections_written} 節を書きました（版番号 {revisions}）。")
        _mark_imported(config_path)
    return 0


# ----------------------------------------------------------------------
# 引数の定義と入口
# ----------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="admin",
        description="Web更新チェッカーの管理用 CLI（Web API なしで URL・設定・ジョブ・DB を扱う）",
    )
    parser.add_argument(
        "--db",
        default=None,
        help="DB のパス（既定: 環境変数 WCM_DB_PATH、なければ <--base-dir>/data/web_cheacker.db）",
    )
    parser.add_argument("--base-dir", default=".", help="プロジェクトのルート。この下の users/ を使う（既定: .）")
    commands = parser.add_subparsers(dest="command", required=True, metavar="<コマンド>")

    profile_parent = argparse.ArgumentParser(add_help=False)
    profile_parent.add_argument("--profile", "-p", required=True, help="プロファイル名")
    yes_parent = argparse.ArgumentParser(add_help=False)
    yes_parent.add_argument("--yes", "-y", action="store_true", help="確認のプロンプトを出さずに実行する")

    def _leaf(
        group: Any, name: str, handler: _Handler, help_text: str, parents: Sequence[argparse.ArgumentParser] = ()
    ) -> argparse.ArgumentParser:
        leaf = group.add_parser(name, parents=list(parents), help=help_text, description=help_text)
        leaf.set_defaults(handler=handler)
        return leaf

    url = commands.add_parser("url", help="監視 URL の一覧・追加・削除").add_subparsers(
        dest="action", required=True, metavar="<操作>"
    )
    url_list = _leaf(url, "list", _cmd_url_list, "URL の一覧を表示する", [profile_parent])
    url_list.add_argument("--json", action="store_true", help="JSON で表示する")
    _leaf(url, "add", _cmd_url_add, "URL を追加する", [profile_parent]).add_argument("url", help="追加する URL")
    _leaf(url, "delete", _cmd_url_delete, "URL を削除する", [profile_parent]).add_argument("url", help="削除する URL")

    config = commands.add_parser("config", help="設定の表示・変更・共通の設定へ戻す").add_subparsers(
        dest="action", required=True, metavar="<操作>"
    )
    config_show = _leaf(config, "show", _cmd_config_show, "有効な設定を表示する", [profile_parent])
    config_show.add_argument("--section", help="表示する節（省略時はすべて）")
    config_show.add_argument("--json", action="store_true", help="JSON で表示する")
    config_set = _leaf(
        config, "set", _cmd_config_set, "項目を指定して設定を変更する（例: scan.worker_threads=4）", [profile_parent]
    )
    config_set.add_argument("assignments", nargs="+", metavar="節.項目=値", help="変更する項目と値")
    config_reset = _leaf(
        config, "reset", _cmd_config_reset, "設定を共通の設定（users/config.yaml）の既定へ戻す", [profile_parent]
    )
    config_reset.add_argument("--section", help="戻す節（省略時はすべて）")

    profile = commands.add_parser("profile", help="プロファイルの DB のデータの操作").add_subparsers(
        dest="action", required=True, metavar="<操作>"
    )
    _leaf(
        profile,
        "delete-data",
        _cmd_profile_delete_data,
        "プロファイルの DB のデータ（URL、ジョブの履歴、設定の値）を削除する",
        [profile_parent, yes_parent],
    )

    job = commands.add_parser("job", help="スキャンのジョブの一覧・取り消し").add_subparsers(
        dest="action", required=True, metavar="<操作>"
    )
    job_list = _leaf(job, "list", _cmd_job_list, "ジョブの履歴を新しい順に表示する")
    job_list.add_argument("--profile", "-p", help="プロファイル名（省略時はすべて）")
    job_list.add_argument("--limit", type=int, default=20, help="表示する件数（既定: 20、最大 100）")
    _leaf(job, "cancel", _cmd_job_cancel, "未終了のジョブを取り消す").add_argument("job_id", help="ジョブの ID")

    # migrate の後ろの引数は main が取り分けて、storage.migrate_cli にそのまま渡す（--dry-run、-h など）
    _leaf(commands, "migrate", _cmd_migrate, "DB スキーマを最新へ移行する（引数は storage.migrate_cli にそのまま渡す）")

    export = _leaf(
        commands,
        "export",
        _cmd_export,
        "前の版へ戻すために、cheacker_url.json と config.yaml を書き出す",
        [profile_parent],
    )
    export.add_argument("output_dir", help="書き出し先のディレクトリ")
    export.add_argument("--force", action="store_true", help="書き出し先の同名のファイルを上書きする")

    _leaf(
        commands,
        "import",
        _cmd_import,
        "プロファイルのディレクトリの cheacker_url.json と config.yaml で、DB のデータを置き換える（取り込み直し）",
        [profile_parent, yes_parent],
    )
    return parser


def _resolve_context(args: argparse.Namespace) -> _Context:
    base_dir = Path(args.base_dir)
    db_text = args.db or os.environ.get("WCM_DB_PATH")
    db_path = Path(db_text) if db_text else base_dir / DEFAULT_DB_RELATIVE_PATH
    return _Context(db_path=db_path, base_dir=base_dir)


def _run(handler: _Handler, args: argparse.Namespace, ctx: _Context) -> int:
    """サブコマンドを実行し、既知の例外を終了コードへ対応させる。"""
    try:
        return handler(args, ctx)
    except AdminError as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return exc.exit_code
    except InvalidProfileError as exc:
        print(
            f"エラー: プロファイル名が不正です（英数字・_・- の1〜64文字。予約名は使えません）: {exc}",
            file=sys.stderr,
        )
        return EXIT_ADMIN_INVALID_INPUT
    except ConfigValidationError as exc:
        print("エラー: 設定の値が一元定義（config/config_schema.json）に合いません。", file=sys.stderr)
        for message in exc.errors:
            print(f"  - {message}", file=sys.stderr)
        return EXIT_ADMIN_INVALID_INPUT
    except InvalidUrlError as exc:
        print(f"エラー: URL が不正です: {exc}", file=sys.stderr)
        return EXIT_ADMIN_INVALID_INPUT
    except DuplicateUrlError as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return EXIT_ADMIN_REFUSED
    except ScanAlreadyRunningError as exc:
        print(
            f"エラー: このプロファイルに実行中のジョブ {exc.job_id} があるため、何も変更していません。"
            "終わるのを待つか、job cancel で取り消してから、もう一度実行してください。",
            file=sys.stderr,
        )
        return EXIT_SCAN_ALREADY_RUNNING
    except (UrlFileUnreadableError, ConfigFileUnreadableError) as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return EXIT_URL_FILE_UNREADABLE
    except SchemaError as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return exc.exit_code
    except sqlite3.Error as exc:
        print(f"エラー: DB の操作に失敗しました（{type(exc).__name__}: {exc}）。", file=sys.stderr)
        return 1


_GLOBAL_OPTIONS_WITH_VALUE = ("--db", "--base-dir")


def _command_index(argv: Sequence[str]) -> int | None:
    """全体の引数（``--db``、``--base-dir``）を読み飛ばして、最初のコマンドの位置を返す。"""
    index = 0
    while index < len(argv):
        token = argv[index]
        if token in _GLOBAL_OPTIONS_WITH_VALUE:
            index += 2
        elif token.startswith("-"):
            index += 1
        else:
            return index
    return None


def main(argv: Sequence[str] | None = None) -> int:
    arg_list = list(sys.argv[1:] if argv is None else argv)
    # migrate の後ろの引数は、argparse に解釈させず、そのまま migrate_cli に渡す
    migrate_args: list[str] | None = None
    index = _command_index(arg_list)
    if index is not None and arg_list[index] == "migrate":
        migrate_args = arg_list[index + 1 :]
        arg_list = arg_list[: index + 1]
    args = _build_parser().parse_args(arg_list)
    if migrate_args is not None:
        args.migrate_args = migrate_args
    return _run(args.handler, args, _resolve_context(args))


if __name__ == "__main__":
    raise SystemExit(main())
