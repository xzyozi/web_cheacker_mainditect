"""Web API 向けのフェイルクローズ認証・署名付き Bearer トークン管理（#104）。"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Mapping


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode((text + padding).encode("ascii"))


def hash_password(password: str, salt: bytes | None = None, iterations: int = 200_000) -> str:
    """PBKDF2-HMAC-SHA256 でパスワードをハッシュ化する。"""
    used_salt = salt if salt is not None else secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), used_salt, iterations)
    return f"pbkdf2_sha256${iterations}${used_salt.hex()}${digest.hex()}"


def _verify_pbkdf2_hash(candidate: str, stored_hash: str) -> bool:
    parts = stored_hash.split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        return False
    try:
        iterations = int(parts[1])
        salt = bytes.fromhex(parts[2])
        expected_digest = bytes.fromhex(parts[3])
    except ValueError:
        return False
    if iterations < 1:
        return False
    actual_digest = hashlib.pbkdf2_hmac("sha256", candidate.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(actual_digest, expected_digest)


@dataclass(frozen=True)
class AuthConfig:
    """Web API 認証設定。いずれかの認証手段が設定されるまでフェイルクローズとする。"""

    static_token: str | None = None
    password_plain: str | None = None
    password_hash: str | None = None
    token_secret: str = field(default_factory=lambda: secrets.token_hex(32))
    token_ttl_seconds: int = 86400

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> AuthConfig:
        """環境変数から認証設定を読み込む。"""
        source = os.environ if env is None else env
        ttl_raw = source.get("WCM_TOKEN_TTL_SECONDS", "86400").strip()
        try:
            ttl = max(60, int(ttl_raw))
        except ValueError:
            ttl = 86400
        return cls(
            static_token=source.get("WCM_AUTH_TOKEN") or None,
            password_plain=source.get("WCM_AUTH_PASSWORD") or None,
            password_hash=source.get("WCM_AUTH_PASSWORD_HASH") or None,
            token_secret=source.get("WCM_TOKEN_SECRET") or secrets.token_hex(32),
            token_ttl_seconds=ttl,
        )

    @property
    def is_configured(self) -> bool:
        """少なくとも1つの認証資格情報が構成されているか返す。"""
        return bool(self.static_token or self.password_plain or self.password_hash)

    @property
    def login_enabled(self) -> bool:
        """パスワードによるログイン（トークン発行）が利用可能か返す。"""
        return bool(self.password_plain or self.password_hash)

    def verify_password(self, candidate: str) -> bool:
        """入力パスワードを定数時間比較で検証する。"""
        if not candidate:
            return False
        if self.password_hash and _verify_pbkdf2_hash(candidate, self.password_hash):
            return True
        if self.password_plain and hmac.compare_digest(candidate, self.password_plain):
            return True
        return False

    def issue_token(self, subject: str = "operator", now: float | None = None) -> tuple[str, int]:
        """署名付きステートレストークンと有効期限（epoch秒）を発行する。"""
        issued_at = int(time.time() if now is None else now)
        expires_at = issued_at + self.token_ttl_seconds
        payload = json.dumps(
            {"sub": subject, "iat": issued_at, "exp": expires_at},
            separators=(",", ":"),
        ).encode("utf-8")
        encoded_payload = _b64url_encode(payload)
        sig = hmac.new(self.token_secret.encode("utf-8"), encoded_payload.encode("ascii"), hashlib.sha256).digest()
        return f"{encoded_payload}.{_b64url_encode(sig)}", expires_at

    def verify_bearer_token(self, token: str, now: float | None = None) -> str | None:
        """静的トークンまたは署名付きトークンを検証し、有効なら subject 名を返す。"""
        if not token:
            return None
        if self.static_token and hmac.compare_digest(token, self.static_token):
            return "api-token"

        if "." not in token:
            return None
        encoded_payload, encoded_sig = token.split(".", 1)
        expected_sig = hmac.new(
            self.token_secret.encode("utf-8"), encoded_payload.encode("ascii"), hashlib.sha256
        ).digest()
        try:
            actual_sig = _b64url_decode(encoded_sig)
            payload_bytes = _b64url_decode(encoded_payload)
        except (ValueError, UnicodeEncodeError):
            return None

        if not hmac.compare_digest(actual_sig, expected_sig):
            return None

        try:
            payload = json.loads(payload_bytes.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None
        if not isinstance(payload, dict):
            return None

        exp = payload.get("exp")
        sub = payload.get("sub")
        current_ts = time.time() if now is None else now
        if not isinstance(exp, (int, float)) or exp <= current_ts:
            return None
        if not isinstance(sub, str) or not sub:
            return None
        return sub
