"""Web API 認証用のパスワードハッシュ・秘密鍵を生成する CLI（#104）。"""

from __future__ import annotations

import argparse
import getpass
import secrets
import sys

from .auth import hash_password


def _read_password(*, from_stdin: bool) -> str:
    if from_stdin:
        return sys.stdin.readline().rstrip("\r\n")
    password = getpass.getpass("ログイン用パスワード: ")
    confirm = getpass.getpass("確認のため再入力: ")
    if password != confirm:
        raise ValueError("入力されたパスワードが一致しません。")
    return password


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Web API 認証用の WCM_AUTH_PASSWORD_HASH / WCM_TOKEN_SECRET を生成する"
    )
    parser.add_argument(
        "--hash-only",
        action="store_true",
        help="環境変数行（server.env 形式）ではなくパスワードハッシュ文字列のみを出力する",
    )
    parser.add_argument(
        "--stdin",
        action="store_true",
        help="標準入力の1行目からパスワードを読み取る（パイプ・自動実行向け）",
    )
    args = parser.parse_args(argv)

    try:
        password = _read_password(from_stdin=args.stdin)
    except ValueError as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return 1

    if not password:
        print("エラー: 空のパスワードは設定できません。", file=sys.stderr)
        return 1

    pw_hash = hash_password(password)
    if args.hash_only:
        print(pw_hash)
        return 0

    token_secret = secrets.token_hex(32)
    print("# 以下を .env または server.env（~/.config/web-cheacker/server.env /")
    print("# Windows: %USERPROFILE%\\.config\\web-cheacker\\server.env）に追記してください")
    print(f"WCM_AUTH_PASSWORD_HASH='{pw_hash}'")
    print(f"WCM_TOKEN_SECRET='{token_secret}'")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
