"""Windows 共通起動ランチャー（scripts/_launcher.py）の単体テスト。"""

from __future__ import annotations

import os
from pathlib import Path
import sys

import pytest

from scripts import _launcher as launcher


def test_parse_env_file_strips_bom_comments_and_matching_quotes(tmp_path: Path):
    env_file = tmp_path / "server.env"
    env_file.write_text(
        "\ufeff# comment\n"
        "\n"
        "export WCM_AUTH_PASSWORD_HASH='pbkdf2_sha256$200000$abc$def=='\n"
        'WCM_BASE_PATH="/web-checker"\n'
        "WCM_PORT=8090\n",
        encoding="utf-8",
    )

    parsed = launcher.parse_env_file(env_file)

    assert parsed == {
        "WCM_AUTH_PASSWORD_HASH": "pbkdf2_sha256$200000$abc$def==",
        "WCM_BASE_PATH": "/web-checker",
        "WCM_PORT": "8090",
    }


def test_load_env_merges_dotenv_and_server_env_without_overriding_explicit_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    fake_home = tmp_path / "home"
    server_env = fake_home / ".config" / "web-cheacker" / "server.env"
    server_env.parent.mkdir(parents=True)
    server_env.write_text(
        "WCM_AUTH_TOKEN=from-server-env\nWCM_HOST=127.0.0.1\nWCM_PORT=8090\n",
        encoding="utf-8",
    )
    (tmp_path / ".env").write_text(
        "WCM_AUTH_TOKEN=from-dotenv\nWCM_BASE_PATH=/from-dotenv\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(Path, "home", lambda: fake_home)

    env = launcher.load_env(tmp_path, base_env={"WCM_PORT": "9000", "PYTHONPATH": "/existing"})

    assert env["WCM_AUTH_TOKEN"] == "from-server-env"
    assert env["WCM_BASE_PATH"] == "/from-dotenv"
    assert env["WCM_HOST"] == "127.0.0.1"
    assert env["WCM_PORT"] == "9000"
    assert env["PYTHONPATH"] == f"{tmp_path / 'src'}{os.pathsep}/existing"


def test_load_env_raises_when_explicit_wcm_env_file_is_missing(tmp_path: Path):
    missing = tmp_path / "missing.env"

    with pytest.raises(FileNotFoundError, match="WCM_ENV_FILE"):
        launcher.load_env(tmp_path, base_env={"WCM_ENV_FILE": str(missing)})


def test_build_command_enforces_fail_closed_auth_for_web_except_help(tmp_path: Path):
    with pytest.raises(RuntimeError, match="フェイルクローズ"):
        launcher.build_command("web", [], root_dir=tmp_path, env={})

    help_cmd = launcher.build_command("web", ["--help"], root_dir=tmp_path, env={}, python_executable=sys.executable)
    assert help_cmd == [sys.executable, "-m", "web_api.server", "--help"]


def test_build_command_applies_host_port_env_defaults_unless_overridden(tmp_path: Path):
    env = {"WCM_AUTH_TOKEN": "tok", "WCM_HOST": "127.0.0.1", "WCM_PORT": "8090"}

    default_cmd = launcher.build_command("web", [], root_dir=tmp_path, env=env, python_executable="py")
    assert default_cmd == ["py", "-m", "web_api.server", "--host", "127.0.0.1", "--port", "8090"]

    override_cmd = launcher.build_command("web", ["--port", "9090"], root_dir=tmp_path, env=env, python_executable="py")
    assert override_cmd == ["py", "-m", "web_api.server", "--host", "127.0.0.1", "--port", "9090"]


def test_build_command_scan_and_migrate(tmp_path: Path):
    scan_cmd = launcher.build_command("scan", ["my_profile"], root_dir=tmp_path, env={}, python_executable="py")
    assert scan_cmd == ["py", str(tmp_path / "src" / "web-cheackerV3.py"), "my_profile"]

    migrate_cmd = launcher.build_command("migrate", ["--dry-run"], root_dir=tmp_path, env={}, python_executable="py")
    assert migrate_cmd == ["py", "-m", "storage.migrate_cli", "--dry-run"]

    admin_cmd = launcher.build_command(
        "admin", ["url", "list", "-p", "jav"], root_dir=tmp_path, env={}, python_executable="py"
    )
    assert admin_cmd == ["py", "-m", "storage.admin_cli", "url", "list", "-p", "jav"]

    hash_cmd = launcher.build_command("gen-hash", ["--hash-only"], root_dir=tmp_path, env={}, python_executable="py")
    assert hash_cmd == ["py", "-m", "web_api.hash_cli", "--hash-only"]
