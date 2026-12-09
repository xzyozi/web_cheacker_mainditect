"""SQLite 上の URL 状態スナップショット保持・差分判定・変更行保存を行うモジュール。"""

from __future__ import annotations

import hashlib
import logging
import os
import threading

import pandas as pd

from content_extractor import DOMTreeSt
from storage import SQLiteStateStore
from utils.datetime_utils import utc_now_iso

logger = logging.getLogger("web-cheacker")

# スキャンが書く項目。save_data は、この項目が読み込み時や前回の保存時から変わった行だけを書く
SCAN_STATE_KEYS = (
    "url",
    "result_vl",
    "updated_datetime",
    "full_scan_datetime",
    "css_selector_list",
    "web_page_type",
    "image_filename",
)
DATA_COLUMNS = ("id", "url", "run_code", *SCAN_STATE_KEYS[1:])


class DataManager:
    """URL の状態を `SQLiteStateStore` から読み、スキャン結果の項目だけを URL の行ごとに書く（ADR-004 2.4）。"""

    def __init__(self, store: SQLiteStateStore, profile: str, job_id: str | None = None) -> None:
        self.store = store
        self.profile = profile
        # 持っているスキャンのジョブの ID。渡すと、保存のたびに、ジョブが running であることを確かめてから書く
        self.job_id = job_id
        self.lock = threading.Lock()

        rows = store.list_urls(profile)
        self.df = pd.DataFrame([{key: row[key] for key in DATA_COLUMNS} for row in rows], columns=list(DATA_COLUMNS))
        self.df = self.df.fillna({"web_page_type": "", "result_vl": "", "full_scan_datetime": "", "image_filename": ""})
        self.df["css_selector_list"] = self.df["css_selector_list"].apply(lambda x: x if isinstance(x, list) else [])

        self.before_df = self.df.copy()
        self._saved_state = {int(row["id"]): self._scan_state(row) for _, row in self.df.iterrows()}
        logger.info(f"Loaded data:\n{self.df}")

    @staticmethod
    def _scan_state(row) -> dict:
        return {key: (list(row[key]) if key == "css_selector_list" else row[key]) for key in SCAN_STATE_KEYS}

    def get_record_as_dict(self, index: int) -> dict:
        return self.df.loc[index].to_dict()

    def update_scan_metadata(self, index: int, dom_tree: DOMTreeSt) -> None:
        """セレクタ一覧・ページ種別・URL（リダイレクトや最新ページ追従時の変更）のみを更新する。"""
        logger.debug(f"Updating with selectors: {dom_tree.css_selector_list}")

        self.df.at[index, "css_selector_list"] = dom_tree.css_selector_list
        self.df.at[index, "web_page_type"] = dom_tree.web_type

        if dom_tree.url != self.df.at[index, "url"]:
            self.df.at[index, "url"] = dom_tree.url

    def update_scan_result(self, index: int, dom_tree: DOMTreeSt, new_hash: str | None = None) -> None:
        """スキャン成功時の結果をまとめて DataFrame に書き込む。"""
        if new_hash is None:
            new_hash = hashlib.sha256(str(dom_tree.links).encode()).hexdigest()

        logger.info(f" ## UPDATE ## - index : {index} - {new_hash}")

        self.df.at[index, "result_vl"] = new_hash
        self.df.at[index, "updated_datetime"] = utc_now_iso()
        self.update_scan_metadata(index, dom_tree)

    def update_full_scan_timestamp(self, index: int) -> None:
        """Full スキャンのタイムスタンプのみを更新する。"""
        self.df.at[index, "full_scan_datetime"] = utc_now_iso()

    def clear_scan_data(self, index: int) -> None:
        """スキャン失敗時に次回の Full スキャンを促すためにデータをクリアする。"""
        logger.warning(f"Clearing scan data for index: {index} to force full scan next time.")
        self.df.at[index, "css_selector_list"] = []
        self.df.at[index, "full_scan_datetime"] = ""

    def update_image_filename(self, url: str, filename: str) -> None:
        """指定 URL の image_filename をファイル名部分のみで更新する。"""
        index = self.df[self.df["url"] == url].index
        if not index.empty:
            base_filename = os.path.basename(filename)
            self.df.loc[index, "image_filename"] = base_filename
            logger.info(f"Updated image_filename for {url} to {base_filename}")

    def save_data(self) -> None:
        """前回の保存から変わった行だけを URL の行ごとに SQLite へ書き込む。"""
        with self.lock:
            now = utc_now_iso()
            updates = []
            states: dict[int, dict] = {}
            for index, row in self.df.iterrows():
                row_id = int(row["id"])
                state = self._scan_state(row)
                states[row_id] = state
                if state != self._saved_state.get(row_id):
                    updates.append({"id": row_id, "run_code": now, **state})
                    self.df.at[index, "run_code"] = now
            if updates:
                if self.job_id is None:
                    self.store.update_scan_results(self.profile, updates)
                else:
                    # ジョブを失っていれば JobLostError で何も書かれない（取り消された、時間切れ）
                    self.store.update_scan_results(self.profile, updates, job_id=self.job_id)
            self._saved_state = states

    def chk_diff(self) -> list:
        diff_mask = self.df["result_vl"] != self.before_df["result_vl"]
        diff_urls = self.df.loc[diff_mask, "url"].tolist()
        logger.info(f"Found {len(diff_urls)} updated URLs: {diff_urls}")
        return diff_urls
