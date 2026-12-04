import importlib.util
import logging
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

import pytest
import yaml

from storage import ConfigFileUnreadableError, ConfigSectionChange, SQLiteStateStore

ROOT = Path(__file__).resolve().parent.parent
SCREENSHOT_DEFAULTS = {"enabled": False, "email_width": 500, "permanent_width": 1920}


def _load_web_checker_module():
    """`web-cheackerV3.py` をログファイル生成の副作用なしに読み込む。"""
    module_path = ROOT / "src" / "web-cheackerV3.py"
    test_logger = logging.getLogger("test_web_cheacker_v3")
    test_logger.setLevel(logging.DEBUG)
    test_logger.propagate = True

    spec = importlib.util.spec_from_file_location("web_cheacker_v3_under_test", module_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch("utils.setup_logger.setup_logger", return_value=test_logger):
        spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def web_checker_module():
    return _load_web_checker_module()


@pytest.fixture(autouse=True)
def _isolated_db(tmp_path, monkeypatch):
    """設定の正本（SQLite）を一時ディレクトリに置く。"""
    monkeypatch.setenv("WCM_DB_PATH", str(tmp_path / "data" / "web_cheacker.db"))


def _store(tmp_path: Path) -> SQLiteStateStore:
    return SQLiteStateStore(tmp_path / "data" / "web_cheacker.db")


def _import_profile_config(tmp_path: Path, username: str = "jav"):
    """スキャンの入口（main）と同じく、プロファイルの config.yaml を一度だけ取り込む。"""
    return _store(tmp_path).import_config_file_once(username, tmp_path / "users" / username / "config.yaml")


def _prepare_user_dir(base_dir: Path, username: str = "jav") -> Path:
    user_dir = base_dir / "users" / username
    user_dir.mkdir(parents=True, exist_ok=True)
    (user_dir / "mail.yaml").write_text(
        yaml.safe_dump({"gmail": {"receiver_mail": "a@example.com", "account": "b@example.com", "password": "pw"}}),
        encoding="utf-8",
    )
    return user_dir


def test_load_app_config_prefers_imported_user_config(tmp_path, monkeypatch, caplog, web_checker_module):
    """ユーザー側と共通側の両方がある場合は、取り込んだユーザー側の設定を優先する。ファイルにない節は既定値になる。"""
    monkeypatch.chdir(tmp_path)
    user_dir = _prepare_user_dir(tmp_path, "jav")
    (tmp_path / "users" / "config.yaml").write_text(
        yaml.safe_dump(
            {"notification": {"type": "none"}, "scan": {"worker_threads": 1}, "screenshot": {"enabled": True}}
        ),
        encoding="utf-8",
    )
    (user_dir / "config.yaml").write_text(
        yaml.safe_dump({"notification": {"type": "email"}, "scan": {"worker_threads": 4}}),
        encoding="utf-8",
    )
    assert _import_profile_config(tmp_path).status == "imported"

    with caplog.at_level(logging.INFO, logger="test_web_cheacker_v3"):
        user = web_checker_module.User("jav")

    # 共通の screenshot.enabled: true は使わない（前の版と同じく、プロファイルのファイルにない節は既定値）
    assert user.config == {
        "notification": {"type": "email"},
        "scan": {"worker_threads": 4},
        "screenshot": SCREENSHOT_DEFAULTS,
    }
    assert any(
        record.levelno == logging.INFO
        and "Loaded app config for profile 'jav' (scan=profile, notification=profile, screenshot=profile)"
        in record.message
        for record in caplog.records
    )


def test_load_app_config_falls_back_to_common_config(tmp_path, monkeypatch, caplog, web_checker_module):
    """ユーザー側に無く共通側だけにある場合は users/config.yaml の節を使う。"""
    monkeypatch.chdir(tmp_path)
    _prepare_user_dir(tmp_path, "jav")
    (tmp_path / "users" / "config.yaml").write_text(
        yaml.safe_dump({"notification": {"type": "email"}, "screenshot": {"enabled": True}}),
        encoding="utf-8",
    )
    assert _import_profile_config(tmp_path).status == "no_file"

    with caplog.at_level(logging.INFO, logger="test_web_cheacker_v3"):
        user = web_checker_module.User("jav")

    assert user.config == {"notification": {"type": "email"}, "screenshot": {"enabled": True}}
    assert any(
        record.levelno == logging.INFO and "notification=common, screenshot=common" in record.message
        for record in caplog.records
    )


def test_load_app_config_resolves_each_section_separately(tmp_path, monkeypatch, web_checker_module):
    """節ごとに、プロファイルの行があればそれ、なければ（値が NULL でも）共通の設定の節を使う。"""
    monkeypatch.chdir(tmp_path)
    _prepare_user_dir(tmp_path, "jav")
    common = tmp_path / "users" / "config.yaml"
    common.write_text(
        yaml.safe_dump({"scan": {"worker_threads": 1}, "notification": {"type": "none"}}), encoding="utf-8"
    )
    store = _store(tmp_path)
    saved = store.save_profile_config(
        "jav",
        {
            "scan": ConfigSectionChange(None, {"worker_threads": 6}),
            "notification": ConfigSectionChange(None, None),
        },
        common,
    )
    assert saved.sections["notification"].revision is not None

    user = web_checker_module.User("jav", store)

    assert user.config == {"scan": {"worker_threads": 6}, "notification": {"type": "none"}}


def test_load_app_config_warns_and_uses_empty_dict_when_neither_exists(
    tmp_path, monkeypatch, caplog, web_checker_module
):
    """ユーザー側にも共通側にも無い場合は警告を出して空辞書を返す。"""
    monkeypatch.chdir(tmp_path)
    _prepare_user_dir(tmp_path, "jav")

    with caplog.at_level(logging.WARNING, logger="test_web_cheacker_v3"):
        user = web_checker_module.User("jav")

    assert user.config == {}
    assert any(
        record.levelno == logging.WARNING and "No app config for profile 'jav'" in record.message
        for record in caplog.records
    )


def test_load_app_config_imports_empty_yaml_as_defaults(tmp_path, monkeypatch, web_checker_module):
    """空の config.yaml（yaml.safe_load が None を返す）は、すべての節を既定値で取り込む（共通の設定は使わない）。"""
    monkeypatch.chdir(tmp_path)
    user_dir = _prepare_user_dir(tmp_path, "jav")
    (tmp_path / "users" / "config.yaml").write_text(yaml.safe_dump({"notification": {"type": "email"}}), "utf-8")
    (user_dir / "config.yaml").write_text("", encoding="utf-8")
    _import_profile_config(tmp_path)

    user = web_checker_module.User("jav")

    assert user.config == {
        "scan": {"worker_threads": 2, "timeout_per_url": 60},
        "notification": {"type": "none", "notify_on_error": False},
        "screenshot": SCREENSHOT_DEFAULTS,
    }
    assert user.email_enabled is False


def test_invalid_yaml_is_refused_with_exit_code_81(tmp_path, monkeypatch, web_checker_module):
    """不正な YAML 構文の config.yaml は取り込まず（名前も変えず）、終了コード 81 の例外で止める。"""
    monkeypatch.chdir(tmp_path)
    user_dir = _prepare_user_dir(tmp_path, "jav")
    (user_dir / "config.yaml").write_text("scan: [invalid", encoding="utf-8")

    with pytest.raises(ConfigFileUnreadableError) as excinfo:
        _import_profile_config(tmp_path)

    assert excinfo.value.exit_code == 81
    assert (user_dir / "config.yaml").is_file()


@pytest.mark.asyncio
async def test_main_stops_before_scanning_when_config_is_unreadable(tmp_path, monkeypatch, web_checker_module):
    """スキャンの入口で取り込めない config.yaml があれば、User を作る前（mail.yaml を読む前）に止まる。"""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["web-cheackerV3.py", "jav"])
    user_dir = tmp_path / "users" / "jav"
    user_dir.mkdir(parents=True)
    (user_dir / "config.yaml").write_text("notification: [a]\n", encoding="utf-8")
    launched: list[bool] = []
    monkeypatch.setattr(web_checker_module, "async_playwright", lambda: launched.append(True))

    with pytest.raises(ConfigFileUnreadableError) as excinfo:
        await web_checker_module.main()

    assert excinfo.value.exit_code == 81
    assert launched == []
    assert (user_dir / "config.yaml").is_file()


def test_cli_process_exits_with_81_for_unreadable_config(tmp_path):
    """スキャンの CLI を実際に起動すると、取り込めない config.yaml で終了コード 81 で終わる。"""
    user_dir = tmp_path / "users" / "jav"
    user_dir.mkdir(parents=True)
    (user_dir / "config.yaml").write_text("scan: [\n", encoding="utf-8")
    env = {
        **os.environ,
        "PYTHONPATH": str(ROOT / "src"),
        "WCM_DB_PATH": str(tmp_path / "data" / "web_cheacker.db"),
        "PYTHONIOENCODING": "utf-8",
    }

    proc = subprocess.run(
        [sys.executable, str(ROOT / "src" / "web-cheackerV3.py"), "jav"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )

    assert proc.returncode == 81, proc.stderr
    assert "config.yaml" in proc.stderr
    assert (user_dir / "config.yaml").is_file()


def test_send_resultmail_uses_fresh_empty_image_list_by_default(tmp_path, monkeypatch, web_checker_module):
    """send_resultmail で image_list 省略時に新しい空リストが使われる（B006 対策）。"""
    monkeypatch.chdir(tmp_path)
    user_dir = _prepare_user_dir(tmp_path, "jav")
    (user_dir / "config.yaml").write_text(
        yaml.safe_dump({"notification": {"type": "email"}}),
        encoding="utf-8",
    )
    _import_profile_config(tmp_path)
    user = web_checker_module.User("jav")

    with patch.object(web_checker_module, "send_email") as mock_send:
        user.send_resultmail("body", "html")
        passed_images = mock_send.call_args.kwargs["image_list"]
        assert passed_images == []
        passed_images.append("mutated.png")

        user.send_resultmail("body2", "html")
        assert mock_send.call_args.kwargs["image_list"] == []


def test_null_notification_section_is_imported_and_disables_email(tmp_path, monkeypatch, web_checker_module):
    """`notification:`（null）は項目のない節として取り込み、起動時に落ちずメール通知は無効になる。"""
    monkeypatch.chdir(tmp_path)
    user_dir = tmp_path / "users" / "jav"
    user_dir.mkdir(parents=True)
    (user_dir / "config.yaml").write_text("notification:\n", encoding="utf-8")
    assert _import_profile_config(tmp_path).status == "imported"

    user = web_checker_module.User("jav")

    assert user.notification_config == {}
    assert user.email_enabled is False


@pytest.mark.parametrize("notification_yaml", ["notification: 1\n", "notification: [a]\n"])
def test_notification_section_that_is_not_a_dict_is_refused(tmp_path, monkeypatch, notification_yaml):
    """`notification` が辞書でない config.yaml は取り込まない（直すまでスキャンを断る）。"""
    monkeypatch.chdir(tmp_path)
    user_dir = tmp_path / "users" / "jav"
    user_dir.mkdir(parents=True)
    (user_dir / "config.yaml").write_text(notification_yaml, encoding="utf-8")

    with pytest.raises(ConfigFileUnreadableError, match="notification"):
        _import_profile_config(tmp_path)


def test_common_config_with_type_none_does_not_require_mail_yaml(tmp_path, monkeypatch, web_checker_module):
    """共通 users/config.yaml だけが `type: none` を指定している場合、mail.yaml が無くても起動できる。"""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "users" / "jav").mkdir(parents=True)
    (tmp_path / "users" / "config.yaml").write_text(
        yaml.safe_dump({"notification": {"type": "none"}}),
        encoding="utf-8",
    )

    user = web_checker_module.User("jav")

    assert user.email_enabled is False
    assert user.yaml_file is None
