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
