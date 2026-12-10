"""プロファイルごとのディレクトリ・アプリケーション設定・メール送信設定を扱うモジュール。"""

from __future__ import annotations

import logging
import os

import yaml

from mail import send_email
from storage import SQLiteStateStore
from utils import util_str

logger = logging.getLogger("web-cheacker")

DEFAULT_STATE_DB_PATH = os.path.join("data", "web_cheacker.db")


def state_db_path() -> str:
    """URL の状態を持つ SQLite のパス。Web API から起動されたときは環境変数 WCM_DB_PATH で同じ DB を渡される。"""
    return os.environ.get("WCM_DB_PATH") or DEFAULT_STATE_DB_PATH


class User:
    """プロファイル固有のディレクトリ・設定・メール送信窓口を管理する。"""

    def __init__(self, directory: str, store: SQLiteStateStore | None = None) -> None:
        util_str.ensure_dir("./users/")

        self.profile = directory
        self.directory = os.path.join("users", directory)

        # 旧 cheacker_url.json の場所。URL の状態は SQLite が正本で、このファイルは最初の1回だけ取り込む（ADR-004 2.4）
        self.data_file_path = os.path.join(self.directory, "cheacker_url.json")
        self.data_file_path = os.path.abspath(self.data_file_path).replace(r"\\", "/")

        self.json_dir_path = os.path.join(self.directory, "json/")
        self.image_dir_path = os.path.join(self.directory, "data", "images")

        util_str.ensure_dir(self.json_dir_path)
        util_str.ensure_dir(self.image_dir_path)

        self.load_app_config(store)
        self.yaml_file = None
        if self.email_enabled:
            self.load_mail_settings()

    @property
    def notification_config(self) -> dict:
        """`notification` セクションを返す。未設定・null・非dictの場合は空dict。"""
        section = self.config.get("notification")
        return section if isinstance(section, dict) else {}

    @property
    def email_enabled(self) -> bool:
        """メール通知が有効（`notification.type == "email"`）か。"""
        return self.notification_config.get("type", "none") == "email"

    def load_mail_settings(self) -> None:
        config_path = os.path.join(self.directory, "mail.yaml")
        logger.debug(config_path)

        with open(config_path) as f:
            self.yaml_file = yaml.safe_load(f)

    def load_app_config(self, store: SQLiteStateStore | None = None) -> None:
        """アプリケーションの設定を節ごとに解決して読み込む（ADR-004 2.4）。"""
        if store is None:
            store = SQLiteStateStore(state_db_path())
        common_config_path = os.path.join(os.path.dirname(os.path.normpath(self.directory)), "config.yaml")
        resolved = store.get_profile_config(self.profile, common_config_path)
        self.config = resolved.config
        sources = ", ".join(f"{name}={section.source}" for name, section in resolved.sections.items())
        if resolved.source == "default":
            logger.warning(
                f"No app config for profile '{self.profile}' in the database or {common_config_path}. "
                "Using default behaviors."
            )
        else:
            logger.info(f"Loaded app config for profile '{self.profile}' ({sources})")

    def send_resultmail(self, body: str, body_type: str, image_list: list[str] | None = None) -> None:
        if image_list is None:
            image_list = []
        if self.yaml_file is not None:
            send_email(
                self.yaml_file,
                self.yaml_file["gmail"]["receiver_mail"],
                body=body,
                body_type=body_type,
                image_list=image_list,
            )
        else:
            logger.warning("not send mail")
