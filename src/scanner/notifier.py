"""差分更新メールおよびエラーレポートの通知制御を行うモジュール。"""

from __future__ import annotations

import html
import logging

from text_struct import text_struct

from .profile import User

logger = logging.getLogger("web-cheacker")


class NotificationManager:
    """プロファイル設定に基づき更新通知およびエラー通知を送信する。"""

    def __init__(self, user: User) -> None:
        self.user = user
        self.config = user.config

    async def send_update_notification(self, diff_urls: list, image_list: list) -> None:
        if not diff_urls:
            return

        logger.info(f"Processing update notifications for {len(diff_urls)} URLs...")

        if not self.user.email_enabled:
            logger.info("Email notification is disabled in config. Skipping.")
            return

        logger.info("Generating HTML body for email...")
        body = text_struct.generate_html(diff_urls, image_list)
        logger.info("Sending update notification email...")
        self.user.send_resultmail(body, body_type="html", image_list=image_list)

    def send_error_notification(self, error_list: list) -> None:
        if not error_list:
            return

        logger.info(f"Processing error notifications for {len(error_list)} errors...")

        if not self.user.email_enabled or not self.user.notification_config.get("notify_on_error", False):
            logger.info("Error notification via email is disabled in config. Skipping.")
            return

        error_body_lines = ["<h1>Web Checker Error Report</h1>", "<ul>"]
        for error_msg in error_list:
            error_body_lines.append(f"<li>{html.escape(str(error_msg))}</li>")
        error_body_lines.append("</ul>")

        logger.info("Sending error report email...")
        self.user.send_resultmail("\n".join(error_body_lines), body_type="html")
