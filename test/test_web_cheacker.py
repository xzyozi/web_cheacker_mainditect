import asyncio
import json
from pathlib import Path
import sys
from unittest.mock import AsyncMock, MagicMock

import pytest
import yaml

from scanner import DataManager, NotificationManager, User, main, process_url_async
import scanner.runner as scanner_runner
import scanner.worker as scanner_worker
from storage import SQLiteStateStore


def _setup_workspace(tmp_path: Path, temp_dir: Path) -> None:
    """`main()` 実行に必要な一時ユーザーディレクトリと設定ファイルを作成する。"""
    user_dir = tmp_path / "users" / "jav"
    user_dir.mkdir(parents=True, exist_ok=True)
    (user_dir / "mail.yaml").write_text(
        yaml.safe_dump({"gmail": {"receiver_mail": "to@example.com", "account": "from@example.com", "password": "pw"}}),
        encoding="utf-8",
    )
    (user_dir / "config.yaml").write_text(
        yaml.safe_dump(
            {
                "notification": {"type": "email"},
                "scan": {"worker_threads": 1},
                "screenshot": {
                    "enabled": True,
                    "temporary_dir": str(temp_dir),
                    "email_width": 500,
                    "permanent_width": 1920,
                },
            }
        ),
        encoding="utf-8",
    )
    (user_dir / "cheacker_url.json").write_text(
        json.dumps(
            [
                {
                    "url": "https://example.com/page",
                    "run_code": "",
                    "result_vl": "old_hash",
                    "updated_datetime": "",
                    "full_scan_datetime": "",
                    "css_selector_list": [],
                    "web_page_type": "",
                    "image_filename": "",
                }
            ]
        ),
        encoding="utf-8",
    )


def _import_config(tmp_path: Path) -> None:
    """スキャンの入口（main）と同じく、プロファイルの config.yaml を既定の DB へ一度だけ取り込む。"""
    store = SQLiteStateStore(tmp_path / "data" / "web_cheacker.db")
    store.import_config_file_once("jav", tmp_path / "users" / "jav" / "config.yaml")


def test_user_skips_mail_settings_when_email_notifications_are_disabled(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    user_dir = tmp_path / "users" / "jav"
    user_dir.mkdir(parents=True)
    (user_dir / "config.yaml").write_text(
        yaml.safe_dump({"notification": {"type": "none"}}),
        encoding="utf-8",
    )
    _import_config(tmp_path)

    user = User("jav")

    assert user.yaml_file is None


def test_user_requires_mail_settings_when_email_notifications_are_enabled(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    user_dir = tmp_path / "users" / "jav"
    user_dir.mkdir(parents=True)
    (user_dir / "config.yaml").write_text(
        yaml.safe_dump({"notification": {"type": "email"}}),
        encoding="utf-8",
    )
    _import_config(tmp_path)

    with pytest.raises(FileNotFoundError, match="mail.yaml"):
        User("jav")


def _mock_playwright(monkeypatch):
    """`async_playwright()` を実ブラウザを起動しないモックへ差し替える。"""
    mock_browser = AsyncMock()
    mock_playwright = MagicMock()
    mock_playwright.chromium.launch = AsyncMock(return_value=mock_browser)

    mock_cm = MagicMock()
    mock_cm.__aenter__ = AsyncMock(return_value=mock_playwright)
    mock_cm.__aexit__ = AsyncMock(return_value=False)

    monkeypatch.setattr(scanner_runner, "async_playwright", lambda: mock_cm)
    return mock_browser


@pytest.mark.asyncio
async def test_main_cleans_temp_dir_when_save_screenshot_raises(tmp_path, monkeypatch):
    """`save_screenshot` が例外を送出しても実行用一時フォルダが削除され、設定側パスは削除されない。"""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["web-cheackerV3.py", "jav"])
    configured_dir = tmp_path / "configured_dir_untouched"
    configured_dir.mkdir(parents=True)
    sentinel = configured_dir / "keep.txt"
    sentinel.write_text("do-not-delete", encoding="utf-8")
    _setup_workspace(tmp_path, configured_dir)
    mock_browser = _mock_playwright(monkeypatch)

    captured_dirs: list[Path] = []

    async def fake_process_url(url, index_num, data_manager, error_list, config, semaphore, browser):
        data_manager.df.at[index_num, "result_vl"] = "new_hash"

    async def fake_save_screenshot(browser, url_list, save_dir, width):
        path_obj = Path(save_dir)
        captured_dirs.append(path_obj)
        assert path_obj != configured_dir
        (path_obj / "shot.png").write_bytes(b"png")
        raise RuntimeError("screenshot failed")

    monkeypatch.setattr(scanner_runner, "process_url_async", fake_process_url)
    monkeypatch.setattr(scanner_runner, "save_screenshot", fake_save_screenshot)

    with pytest.raises(RuntimeError, match="screenshot failed"):
        await main()

    assert len(captured_dirs) == 1
    assert not captured_dirs[0].exists()
    assert sentinel.read_text(encoding="utf-8") == "do-not-delete"
    mock_browser.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_main_cleans_temp_dir_when_notification_raises(tmp_path, monkeypatch):
    """通知送信中に例外が発生した場合も、実行用一時フォルダが確実に削除される。"""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["web-cheackerV3.py", "jav"])
    configured_dir = tmp_path / "configured_dir_untouched"
    configured_dir.mkdir(parents=True)
    _setup_workspace(tmp_path, configured_dir)
    mock_browser = _mock_playwright(monkeypatch)

    captured_dirs: list[Path] = []

    async def fake_process_url(url, index_num, data_manager, error_list, config, semaphore, browser):
        data_manager.df.at[index_num, "result_vl"] = "new_hash"

    async def fake_save_screenshot(browser, url_list, save_dir, width):
        path_obj = Path(save_dir)
        captured_dirs.append(path_obj)
        shot = path_obj / "shot.png"
        shot.write_bytes(b"png")
        return [str(shot)]

    async def fake_send_update_notification(self, diff_urls, image_list):
        assert len(captured_dirs) >= 1
        assert captured_dirs[0].is_dir()
        raise RuntimeError("mail failed")

    monkeypatch.setattr(scanner_runner, "process_url_async", fake_process_url)
    monkeypatch.setattr(scanner_runner, "save_screenshot", fake_save_screenshot)
    monkeypatch.setattr(
        NotificationManager,
        "send_update_notification",
        fake_send_update_notification,
    )

    with pytest.raises(RuntimeError, match="mail failed"):
        await main()

    assert captured_dirs
    assert not captured_dirs[0].exists()
    assert configured_dir.is_dir()
    mock_browser.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_main_cleans_temp_dir_when_async_playwright_raises(tmp_path, monkeypatch):
    """`async_playwright` 内で例外が発生しても実行ごとの一時フォルダのみ削除され、設定値パスは削除されない。"""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["web-cheackerV3.py", "jav"])
    configured_dir = tmp_path / "configured_dir_untouched"
    configured_dir.mkdir(parents=True)
    _setup_workspace(tmp_path, configured_dir)

    mock_playwright = MagicMock()
    mock_playwright.chromium.launch = AsyncMock(side_effect=RuntimeError("launch failed"))
    mock_cm = MagicMock()
    mock_cm.__aenter__ = AsyncMock(return_value=mock_playwright)
    mock_cm.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr(scanner_runner, "async_playwright", lambda: mock_cm)

    cleanup_calls: list[str] = []
    original_cleanup = scanner_runner._cleanup_temp_dir

    def spy_cleanup(path: str) -> None:
        cleanup_calls.append(path)
        original_cleanup(path)

    monkeypatch.setattr(scanner_runner, "_cleanup_temp_dir", spy_cleanup)

    with pytest.raises(RuntimeError, match="launch failed"):
        await main()

    assert len(cleanup_calls) == 1
    assert cleanup_calls[0] != str(configured_dir)
    assert not Path(cleanup_calls[0]).exists()
    assert configured_dir.is_dir()


def _make_sample_manager(tmp_path: Path) -> DataManager:
    """DataManager テスト用に、スキャン済みの URL を1件持つ SQLite ストアを用意する。"""
    store = SQLiteStateStore(tmp_path / "state.db")
    created = store.add_url("jav", "https://example.com/page")
    store.update_scan_results(
        "jav",
        [
            {
                "id": created["id"],
                "run_code": "2026-01-01T00:00:00Z",
                "result_vl": "old_hash",
                "updated_datetime": "2026-01-01T00:00:00Z",
                "css_selector_list": ["main.content"],
                "web_page_type": "plane",
            }
        ],
    )
    return DataManager(store, "jav")


def test_data_manager_save_data_writes_changed_row_to_the_database(tmp_path):
    """DataManager.save_data が、変わった行だけを SQLite へ書くことを確認する。"""
    dm = _make_sample_manager(tmp_path)
    dm.df.at[0, "result_vl"] = "updated_hash"

    dm.save_data()

    saved = dm.store.list_urls("jav")
    assert len(saved) == 1
    assert saved[0]["result_vl"] == "updated_hash"
    assert saved[0]["run_code"] != "2026-01-01T00:00:00Z"
    assert saved[0]["css_selector_list"] == ["main.content"]


def test_data_manager_save_data_preserves_database_on_write_failure(tmp_path, monkeypatch):
    """書き込みに失敗しても DB の内容が変わらず、次の保存で再度書けることを確認する。"""
    dm = _make_sample_manager(tmp_path)
    dm.df.at[0, "result_vl"] = "unsaved_hash"
    original = dm.store.update_scan_results

    def failing_update(profile, updates):
        raise OSError("disk full during write")

    monkeypatch.setattr(dm.store, "update_scan_results", failing_update)
    with pytest.raises(OSError, match="disk full during write"):
        dm.save_data()
    assert dm.store.list_urls("jav")[0]["result_vl"] == "old_hash"

    monkeypatch.setattr(dm.store, "update_scan_results", original)
    dm.save_data()
    assert dm.store.list_urls("jav")[0]["result_vl"] == "unsaved_hash"


@pytest.mark.asyncio
async def test_process_url_async_records_error_list_and_clears_data_on_failure(tmp_path, monkeypatch):
    """Full スキャン失敗時と例外発生時に error_list へ記録され、後続処理が落ちないことを確認する。"""
    dm = _make_sample_manager(tmp_path)
    error_list: list = []
    semaphore = asyncio.Semaphore(1)
    mock_browser = AsyncMock()

    monkeypatch.setattr(scanner_worker, "extract_main_content", AsyncMock(return_value=None))
    await process_url_async("https://example.com/page", 0, dm, error_list, {}, semaphore, mock_browser)

    assert error_list == [["https://example.com/page", "Full scan returned None"]]
    assert dm.df.at[0, "css_selector_list"] == []
    assert dm.df.at[0, "full_scan_datetime"] == ""

    error_list.clear()
    monkeypatch.setattr(scanner_worker, "extract_main_content", AsyncMock(side_effect=RuntimeError("boom")))
    await process_url_async("https://example.com/page", 0, dm, error_list, {}, semaphore, mock_browser)

    assert len(error_list) == 1
    assert error_list[0][0] == "https://example.com/page"
    assert isinstance(error_list[0][1], RuntimeError)
    assert str(error_list[0][1]) == "boom"
