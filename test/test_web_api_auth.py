"""Web API 認証・署名付き Bearer トークンのテスト。"""

from web_api.auth import AuthConfig, hash_password


def test_auth_config_is_fail_closed_when_unconfigured():
    cfg = AuthConfig.from_env({})
    assert cfg.is_configured is False
    assert cfg.login_enabled is False
    assert cfg.verify_password("anything") is False
    assert cfg.verify_bearer_token("anything") is None


def test_static_token_verification():
    cfg = AuthConfig.from_env({"WCM_AUTH_TOKEN": "secret-token-value"})
    assert cfg.is_configured is True
    assert cfg.login_enabled is False
    assert cfg.verify_bearer_token("secret-token-value") == "api-token"
    assert cfg.verify_bearer_token("wrong-token") is None


def test_password_hash_verification_and_signed_token_lifecycle():
    pw_hash = hash_password("s3cr3t-pass", salt=b"0123456789abcdef", iterations=1000)
    cfg = AuthConfig.from_env(
        {
            "WCM_AUTH_PASSWORD_HASH": pw_hash,
            "WCM_TOKEN_SECRET": "signing-secret",
            "WCM_TOKEN_TTL_SECONDS": "300",
        }
    )
    assert cfg.is_configured is True
    assert cfg.login_enabled is True
    assert cfg.verify_password("s3cr3t-pass") is True
    assert cfg.verify_password("wrong") is False

    token, exp = cfg.issue_token("operator", now=1000.0)
    assert exp == 1300
    assert cfg.verify_bearer_token(token, now=1200.0) == "operator"
    # 期限切れ
    assert cfg.verify_bearer_token(token, now=1300.0) is None
    # 改ざん
    tampered = token[:-2] + ("AA" if not token.endswith("AA") else "BB")
    assert cfg.verify_bearer_token(tampered, now=1200.0) is None


def test_hash_cli_outputs_valid_env_lines_and_hash_only(monkeypatch, capsys):
    import io

    from web_api import hash_cli

    monkeypatch.setattr("sys.stdin", io.StringIO("my-secret-pw\n"))
    assert hash_cli.main(["--stdin"]) == 0
    lines = [line for line in capsys.readouterr().out.splitlines() if line and not line.startswith("#")]
    assert len(lines) == 2
    assert lines[0].startswith("WCM_AUTH_PASSWORD_HASH='pbkdf2_sha256$200000$")
    assert lines[0].endswith("'")
    assert lines[1].startswith("WCM_TOKEN_SECRET='")
    assert lines[1].endswith("'")
    generated_hash = lines[0].split("=", 1)[1][1:-1]
    assert AuthConfig(password_hash=generated_hash).verify_password("my-secret-pw") is True

    monkeypatch.setattr("sys.stdin", io.StringIO("another-pw\n"))
    assert hash_cli.main(["--stdin", "--hash-only"]) == 0
    hash_only = capsys.readouterr().out.strip()
    assert hash_only.startswith("pbkdf2_sha256$200000$")
    assert AuthConfig(password_hash=hash_only).verify_password("another-pw") is True


def test_hash_cli_rejects_mismatch_and_empty_password(monkeypatch, capsys):
    import io

    from web_api import hash_cli

    answers = iter(["pw1", "pw2"])
    monkeypatch.setattr("getpass.getpass", lambda _prompt: next(answers))
    assert hash_cli.main([]) == 1
    assert "一致しません" in capsys.readouterr().err

    monkeypatch.setattr("sys.stdin", io.StringIO("\n"))
    assert hash_cli.main(["--stdin"]) == 1
    assert "空のパスワード" in capsys.readouterr().err


def test_hash_cli_interactive_matching_passwords(monkeypatch, capsys):
    from web_api import hash_cli

    answers = iter(["secret-123", "secret-123"])
    monkeypatch.setattr("getpass.getpass", lambda _prompt: next(answers))

    assert hash_cli.main([]) == 0
    out = capsys.readouterr().out
    assert "WCM_AUTH_PASSWORD_HASH='pbkdf2_sha256$200000$" in out
    assert "WCM_TOKEN_SECRET='" in out


def test_auth_config_from_env_invalid_ttl_and_plaintext_password():
    cfg = AuthConfig.from_env({"WCM_AUTH_PASSWORD": "plain-secret", "WCM_TOKEN_TTL_SECONDS": "invalid"})
    assert cfg.token_ttl_seconds == 86400
    assert cfg.verify_password("") is False
    assert cfg.verify_password("plain-secret") is True
    assert cfg.verify_password("wrong") is False


def test_verify_password_rejects_malformed_pbkdf2_hashes():
    for bad_hash in (
        "plain_without_dollars",
        "sha256$100$00$00",
        "pbkdf2_sha256$notanint$00$00",
        "pbkdf2_sha256$10$zzzz$00",
        "pbkdf2_sha256$0$00$00",
    ):
        cfg = AuthConfig(password_hash=bad_hash)
        assert cfg.verify_password("candidate") is False


def test_verify_bearer_token_rejects_malformed_payloads_even_with_valid_signature():
    import base64
    import hashlib
    import hmac

    secret = "signing-secret"
    cfg = AuthConfig(password_plain="pw", token_secret=secret)

    def _sign_encoded(encoded_payload: str) -> str:
        sig = hmac.new(secret.encode("utf-8"), encoded_payload.encode("ascii"), hashlib.sha256).digest()
        sig_b64 = base64.urlsafe_b64encode(sig).rstrip(b"=").decode("ascii")
        return f"{encoded_payload}.{sig_b64}"

    # トークン署名側の不正文字（UnicodeEncodeError / ValueError）
    assert cfg.verify_bearer_token("abc.あ") is None
    assert cfg.verify_bearer_token("a.b") is None

    # 正しい HMAC だが payload が不正 UTF-8 / 不正 JSON / dict でない JSON / 空 subject
    raw_cases = [
        b"\xff\xfe",
        b"{broken-json",
        b"[1, 2, 3]",
        b'{"sub": "", "exp": 9999999999}',
    ]
    for raw in raw_cases:
        encoded = base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")
        assert cfg.verify_bearer_token(_sign_encoded(encoded), now=100.0) is None
