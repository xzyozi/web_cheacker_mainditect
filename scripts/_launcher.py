"""Windows 起動バッチから共通で呼ばれる環境設定・コマンド起動ランチャー。"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

_AUTH_KEYS = ("WCM_AUTH_TOKEN", "WCM_AUTH_PASSWORD", "WCM_AUTH_PASSWORD_HASH")


def parse_env_file(path: Path) -> dict[str, str]:
    """``server.env`` / ``.env`` の各行を ``KEY=VALUE`` として安全に読み取る（``$`` の展開はしない）。"""
    parsed: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        if "=" not in line:
            continue
        key, raw_value = line.split("=", 1)
        key = key.strip()
        if not key:
            continue
        value = raw_value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        parsed[key] = value
    return parsed


def load_env(root_dir: Path, base_env: dict[str, str] | None = None) -> dict[str, str]:
    """実行用環境変数を組み立てる。既存の環境変数を優先し、未設定項目を環境ファイルから補う。"""
    env = dict(os.environ if base_env is None else base_env)
    explicit_keys = set(env.keys())

    explicit_file = env.get("WCM_ENV_FILE", "").strip()
    if explicit_file:
        target = Path(explicit_file)
        if not target.is_file():
            raise FileNotFoundError(f"WCM_ENV_FILE で指定されたファイルが見つかりません: {target}")
        candidates = [target]
    else:
        candidates = [
            root_dir / ".env",
            Path.home() / ".config" / "web-cheacker" / "server.env",
        ]

    file_values: dict[str, str] = {}
    for candidate in candidates:
        if candidate.is_file():
            file_values.update(parse_env_file(candidate))

    for key, value in file_values.items():
        if key not in explicit_keys or not env.get(key):
            env[key] = value

    src_str = str(root_dir / "src")
    current_pp = env.get("PYTHONPATH", "")
    parts = [p for p in current_pp.split(os.pathsep) if p] if current_pp else []
    if src_str not in parts:
        env["PYTHONPATH"] = os.pathsep.join([src_str, *parts])
    return env


def _has_flag(args: list[str], name: str) -> bool:
    prefix = f"{name}="
    return any(arg == name or arg.startswith(prefix) for arg in args)


def build_command(
    subcommand: str,
    args: list[str],
    *,
    root_dir: Path,
    env: dict[str, str],
    python_executable: str | None = None,
) -> list[str]:
    """サブコマンドに応じた Python 実行コマンド列を組み立てる。"""
    py = python_executable or sys.executable
    if subcommand == "scan":
        return [py, str(root_dir / "src" / "web-cheackerV3.py"), *args]
    if subcommand == "migrate":
        return [py, "-m", "storage.migrate_cli", *args]
    if subcommand == "admin":
        return [py, "-m", "storage.admin_cli", *args]
    if subcommand == "gen-hash":
        return [py, "-m", "web_api.hash_cli", *args]
    if subcommand == "web":
        wants_help = any(arg in ("-h", "--help") for arg in args)
        if not wants_help and not any(env.get(key) for key in _AUTH_KEYS):
            raise RuntimeError(
                "Web API サーバーの認証設定が未設定のため起動できません（フェイルクローズ）。\n"
                "以下のいずれかを環境変数、または %USERPROFILE%\\.config\\web-cheacker\\server.env"
                "（または .env）に設定してください:\n"
                "  - WCM_AUTH_PASSWORD_HASH（PBKDF2 ハッシュ、推奨）\n"
                "  - WCM_AUTH_PASSWORD\n"
                "  - WCM_AUTH_TOKEN"
            )
        extra: list[str] = []
        if env.get("WCM_HOST") and not _has_flag(args, "--host"):
            extra.extend(["--host", env["WCM_HOST"]])
        if env.get("WCM_PORT") and not _has_flag(args, "--port"):
            extra.extend(["--port", env["WCM_PORT"]])
        return [py, "-m", "web_api.server", *extra, *args]
    raise ValueError(f"未対応の起動コマンドです: {subcommand}")


def main(argv: list[str] | None = None) -> int:
    raw_args = sys.argv[1:] if argv is None else argv
    if not raw_args:
        print("使い方: _launcher.py <web|scan|migrate|admin|gen-hash> [引数...]", file=sys.stderr)
        return 2
    subcommand, rest = raw_args[0], raw_args[1:]
    root_dir = Path(__file__).resolve().parent.parent

    try:
        env = load_env(root_dir)
        cmd = build_command(subcommand, rest, root_dir=root_dir, env=env)
    except (FileNotFoundError, RuntimeError, ValueError) as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return 1

    try:
        completed = subprocess.run(cmd, cwd=root_dir, env=env, check=False)
    except KeyboardInterrupt:
        return 130
    return int(completed.returncode)


if __name__ == "__main__":
    raise SystemExit(main())
