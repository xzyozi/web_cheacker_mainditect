#!/usr/bin/env python3
"""Web 更新チェッカー向け 2 層性能ベンチマークスクリプト（Issue #139）。

Layer 1 (主軸): ``scanner.runner.main()`` をローカル HTTP サーバー + 実 Chromium で完走させる E2E ベンチ。
Layer 2 (補助): ブラウザ不要・決定論的なコア処理（DOM スコアリング / SQLite + DataManager / Web API）ベンチ。
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Callable
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from pathlib import Path
import statistics
import sys
import tempfile
import threading
import time
import tracemalloc
from typing import Any

from aiohttp.test_utils import TestClient, TestServer
from playwright.async_api import async_playwright

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from content_extractor.make_tree import _build_dom_tree  # noqa: E402
from content_extractor.scorer import MainContentScorer  # noqa: E402
from scanner import DataManager  # noqa: E402
import scanner.runner as scanner_runner  # noqa: E402
from storage import ConfigSectionChange, SQLiteStateStore  # noqa: E402
from utils.datetime_utils import utc_now_iso  # noqa: E402
from web_api.auth import AuthConfig  # noqa: E402
from web_api.server import create_app  # noqa: E402


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


def _build_local_article_html(page_idx: int, article_count: int = 8) -> str:
    articles = "\n".join(
        f"""
        <article>
          <h2><a href="/article/{page_idx}_{i}.html">記事タイトル {page_idx}-{i}</a></h2>
          <p>これはテストページ {page_idx} の記事 {i} の本文テキストです。抽出対象として十分な文字数を確保します。</p>
        </article>"""
        for i in range(article_count)
    )
    return f"""<!DOCTYPE html>
<html lang="ja">
<head>
  <meta charset="UTF-8">
  <title>ベンチマークページ {page_idx}</title>
  <style>
    body {{ margin: 0; font-family: sans-serif; }}
    header {{ height: 80px; background: #eee; }}
    nav a {{ display: inline-block; margin: 20px; }}
    main {{ width: 70%; margin: 20px auto; min-height: 600px; }}
    article {{ margin-bottom: 24px; }}
    footer {{ height: 60px; background: #ddd; }}
  </style>
</head>
<body>
  <header><nav>
    <a href="/nav/home.html">ホーム</a>
    <a href="/nav/about.html">概要</a>
  </nav></header>
  <main>{articles}</main>
  <footer><a href="/footer/terms.html">利用規約</a></footer>
</body>
</html>
"""


def _build_synthetic_dom(branch_count: int = 200, children_per_branch: int = 9) -> dict[str, Any]:
    """約 2,000 ノードの決定論的 DOM 辞書ツリーを生成する。"""
    children: list[dict[str, Any]] = []
    for i in range(branch_count):
        sub_nodes = []
        for j in range(children_per_branch):
            sub_nodes.append(
                {
                    "tag": "p" if j % 2 == 0 else "a",
                    "id": f"item_{i}_{j}",
                    "attributes": {"class": "entry-link" if j % 2 else "entry-text"},
                    "rect": {"x": 120.0, "y": float(100 + i * 24), "width": 640.0, "height": 22.0},
                    "text": f"記事サマリーテキスト {i}-{j} 十分に長いダミー本文",
                    "links": [f"https://example.com/posts/{i}/{j}"] if j % 2 else [],
                    "children": [],
                }
            )
        children.append(
            {
                "tag": "article",
                "id": f"art_{i}",
                "attributes": {"class": "post-card"},
                "rect": {"x": 100.0, "y": float(100 + i * 30), "width": 800.0, "height": 180.0},
                "text": f"見出し {i}",
                "links": [f"https://example.com/posts/{i}"],
                "children": sub_nodes,
            }
        )
    return {
        "tag": "body",
        "id": "root",
        "attributes": {"class": "main-body"},
        "rect": {"x": 0.0, "y": 0.0, "width": 1280.0, "height": 4000.0},
        "text": "Benchmark root",
        "links": [],
        "children": [
            {
                "tag": "main",
                "id": "content",
                "attributes": {"class": "content-area"},
                "rect": {"x": 80.0, "y": 80.0, "width": 900.0, "height": 3800.0},
                "text": "Main section",
                "links": [],
                "children": children,
            }
        ],
    }


def _check_chromium_available() -> tuple[bool, str]:
    async def _probe() -> None:
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            await browser.close()

    try:
        asyncio.run(_probe())
        return True, ""
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


def _record_bench(
    *,
    label: str,
    layer: str,
    unit: str,
    work_units: int,
    runs: int,
    threshold_rate: float,
    warn_drop_pct: float,
    fn: Callable[[], None],
) -> dict[str, Any]:
    rates: list[float] = []
    elapsed_ms_list: list[float] = []
    peak_kb_list: list[float] = []

    for _ in range(runs):
        tracemalloc.start()
        t0 = time.perf_counter()
        fn()
        dt = max(time.perf_counter() - t0, 1e-9)
        _, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        rates.append(work_units / dt)
        elapsed_ms_list.append(dt * 1000.0)
        peak_kb_list.append(peak_bytes / 1024.0)

    median_rate = statistics.median(rates)
    median_ms = statistics.median(elapsed_ms_list)
    median_peak_kb = statistics.median(peak_kb_list)
    met = median_rate >= threshold_rate
    print(
        f"[{layer}:{label}] median: {median_rate:,.2f} {unit} "
        f"(elapsed={median_ms:.2f}ms, py_peak={median_peak_kb:.1f}KB, "
        f"threshold>={threshold_rate:,.2f}: {'met' if met else 'not met'})"
    )
    return {
        "label": label,
        "layer": layer,
        "unit": unit,
        "work_units": work_units,
        "runs": runs,
        "median_rate": round(median_rate, 2),
        "median_elapsed_ms": round(median_ms, 2),
        "py_peak_kb": round(median_peak_kb, 2),
        "threshold_rate": threshold_rate,
        "warn_drop_pct": warn_drop_pct,
        "threshold_met": met,
        "skipped": False,
    }


def _skipped_bench(
    *,
    label: str,
    layer: str,
    unit: str,
    work_units: int,
    runs: int,
    threshold_rate: float,
    warn_drop_pct: float,
    reason: str,
) -> dict[str, Any]:
    print(f"[{layer}:{label}] SKIPPED ({reason})")
    return {
        "label": label,
        "layer": layer,
        "unit": unit,
        "work_units": work_units,
        "runs": runs,
        "median_rate": 0.0,
        "median_elapsed_ms": 0.0,
        "py_peak_kb": 0.0,
        "threshold_rate": threshold_rate,
        "warn_drop_pct": warn_drop_pct,
        "threshold_met": True,
        "skipped": True,
        "skip_reason": reason,
    }


def _bench_core_scorer(runs: int) -> dict[str, Any]:
    raw_dom = _build_synthetic_dom()

    def _run_once() -> None:
        root = _build_dom_tree(raw_dom)
        scorer = MainContentScorer([root], width=1280.0, height=720.0)
        candidates = scorer.find_candidates()
        if not candidates:
            raise RuntimeError("No candidates scored in synthetic DOM")
        refinement = MainContentScorer([candidates[0]], width=1280.0, height=720.0)
        refinement.score_parent_and_children()

    return _record_bench(
        label="core:scorer(2000_nodes)",
        layer="core",
        unit="pages/s",
        work_units=1,
        runs=runs,
        threshold_rate=0.1,
        warn_drop_pct=-15.0,
        fn=_run_once,
    )


def _bench_core_sqlite_datamanager(runs: int) -> dict[str, Any]:
    url_count = 500
    raw_dom = _build_synthetic_dom(branch_count=10, children_per_branch=2)
    sample_tree = _build_dom_tree(raw_dom)
    sample_tree.css_selector_list = ["main.content-area"]
    sample_tree.web_type = "plane"

    def _run_once() -> None:
        with tempfile.TemporaryDirectory(prefix="wcm_bench_db_") as tmp:
            store = SQLiteStateStore(Path(tmp) / "bench.db")
            for i in range(url_count):
                store.add_url("bench", f"https://example.com/item/{i}")
            manager = DataManager(store, "bench")
            for idx in range(url_count):
                sample_tree.url = f"https://example.com/item/{idx}"
                manager.update_scan_result(idx, sample_tree)
            diffs = manager.chk_diff()
            if len(diffs) != url_count:
                raise RuntimeError(f"Expected {url_count} diffs, got {len(diffs)}")
            manager.save_data()

    return _record_bench(
        label="core:sqlite_datamanager(500_urls)",
        layer="core",
        unit="urls/s",
        work_units=url_count,
        runs=runs,
        threshold_rate=100.0,
        warn_drop_pct=-15.0,
        fn=_run_once,
    )


def _bench_core_web_api(runs: int) -> dict[str, Any]:
    iterations = 40
    reqs_per_iter = 4  # health + list_urls + get_config + patch_config

    async def _run_batch() -> None:
        with tempfile.TemporaryDirectory(prefix="wcm_bench_api_") as tmp:
            base = Path(tmp)
            (base / "users" / "bench").mkdir(parents=True, exist_ok=True)
            db_path = base / "state.db"
            store = SQLiteStateStore(db_path)
            for i in range(25):
                store.add_url("bench", f"https://example.com/page/{i}")
            app = create_app(
                base_dir=base,
                db_path=db_path,
                auth_config=AuthConfig(static_token="bench-secret-token"),
            )
            headers = {"Authorization": "Bearer bench-secret-token"}
            async with TestClient(TestServer(app)) as client:
                for i in range(iterations):
                    r1 = await client.get("/api/health")
                    if r1.status != 200:
                        raise RuntimeError(f"health failed: {r1.status}")
                    r2 = await client.get("/api/profiles/bench/urls", headers=headers)
                    if r2.status != 200:
                        raise RuntimeError(f"list_urls failed: {r2.status}")
                    r3 = await client.get("/api/profiles/bench/config", headers=headers)
                    if r3.status != 200:
                        raise RuntimeError(f"get_config failed: {r3.status}")
                    cfg_payload = await r3.json()
                    rev = cfg_payload["sections"]["scan"]["revision"]
                    scan_val = dict(cfg_payload["config"].get("scan") or {"worker_threads": 2, "timeout_per_url": 60})
                    scan_val["timeout_per_url"] = 30 + (i % 5)
                    r4 = await client.patch(
                        "/api/profiles/bench/config",
                        headers=headers,
                        json={
                            "sections": {"scan": {"revision": rev, "value": scan_val}},
                        },
                    )
                    if r4.status != 200:
                        raise RuntimeError(f"patch_config failed: {r4.status} {await r4.text()}")

    def _run_once() -> None:
        asyncio.run(_run_batch())

    return _record_bench(
        label="core:web_api(160_reqs)",
        layer="core",
        unit="req/s",
        work_units=iterations * reqs_per_iter,
        runs=runs,
        threshold_rate=50.0,
        warn_drop_pct=-15.0,
        fn=_run_once,
    )


def _run_main_in_isolated_dir(
    work_dir: Path,
    db_path: Path,
    profile: str,
) -> None:
    prev_cwd = os.getcwd()
    prev_argv = list(sys.argv)
    prev_db = os.environ.get("WCM_DB_PATH")
    try:
        os.chdir(work_dir)
        sys.argv = ["web-cheackerV3.py", profile]
        os.environ["WCM_DB_PATH"] = str(db_path)
        asyncio.run(scanner_runner.main())
    finally:
        os.chdir(prev_cwd)
        sys.argv = prev_argv
        if prev_db is None:
            os.environ.pop("WCM_DB_PATH", None)
        else:
            os.environ["WCM_DB_PATH"] = prev_db


def _serve_local_pages(root_dir: Path, url_count: int) -> tuple[ThreadingHTTPServer, list[str]]:
    urls: list[str] = []
    for idx in range(url_count):
        (root_dir / f"page_{idx}.html").write_text(_build_local_article_html(idx), encoding="utf-8")
    handler = partial(_QuietHandler, directory=str(root_dir))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    for idx in range(url_count):
        urls.append(f"http://127.0.0.1:{port}/page_{idx}.html")
    return server, urls


def _seed_e2e_profile(work_dir: Path, db_path: Path, profile: str, urls: list[str], *, warm_quick: bool) -> None:
    (work_dir / "users" / profile).mkdir(parents=True, exist_ok=True)
    common_config_path = work_dir / "users" / "config.yaml"
    store = SQLiteStateStore(db_path)
    store.save_profile_config(
        profile,
        {
            "scan": ConfigSectionChange(None, {"worker_threads": 4, "timeout_per_url": 30}),
            "notification": ConfigSectionChange(None, {"type": "none", "notify_on_error": False}),
            "screenshot": ConfigSectionChange(
                None,
                {"enabled": False, "email_width": 500, "permanent_width": 1920},
            ),
        },
        common_config_path,
    )
    now_iso = utc_now_iso()
    updates: list[dict[str, Any]] = []
    for url in urls:
        created = store.add_url(profile, url)
        if warm_quick:
            updates.append(
                {
                    "id": created["id"],
                    "css_selector_list": ["main"],
                    "web_page_type": "plane",
                    "full_scan_datetime": now_iso,
                }
            )
    if updates:
        store.update_scan_results(profile, updates)


def _bench_e2e_run(runs: int, url_count: int, *, warm_quick: bool) -> dict[str, Any]:
    mode = "quick_scan" if warm_quick else "full_scan"
    label = f"e2e:run({mode}, {url_count}urls)"

    def _run_once() -> None:
        with tempfile.TemporaryDirectory(prefix=f"wcm_bench_{mode}_") as tmp:
            tmp_path = Path(tmp)
            site_dir = tmp_path / "site"
            work_dir = tmp_path / "work"
            site_dir.mkdir(parents=True, exist_ok=True)
            work_dir.mkdir(parents=True, exist_ok=True)
            db_path = work_dir / "state.db"

            server, urls = _serve_local_pages(site_dir, url_count)
            try:
                _seed_e2e_profile(work_dir, db_path, "bench", urls, warm_quick=warm_quick)
                _run_main_in_isolated_dir(work_dir, db_path, "bench")
            finally:
                server.shutdown()
                server.server_close()

            store = SQLiteStateStore(db_path)
            saved = store.list_urls("bench")
            if len(saved) != url_count or any(not row.get("result_vl") for row in saved):
                raise RuntimeError(f"E2E {mode} failed to populate result_vl for all {url_count} URLs")

    return _record_bench(
        label=label,
        layer="e2e",
        unit="urls/s",
        work_units=url_count,
        runs=runs,
        threshold_rate=0.2,
        warn_drop_pct=-25.0,
        fn=_run_once,
    )


def _quiet_scanner_logs() -> None:
    for name in ("web-cheacker", "content_extractor", "storage"):
        logging.getLogger(name).setLevel(logging.WARNING)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Web 更新チェッカー 2 層性能ベンチマーク")
    parser.add_argument("--json-out", type=Path, required=True, help="出力 JSON パス")
    parser.add_argument("--runs", type=int, default=3, help="各ケースの反復回数（最小 3）")
    parser.add_argument("--e2e-urls", type=int, default=8, help="E2E run ベンチのローカル URL 数")
    parser.add_argument(
        "--e2e",
        choices=("auto", "always", "skip"),
        default="auto",
        help="E2E(Chromium)ベンチの実行方針: auto(未導入ならスキップ), always(必須), skip",
    )
    args = parser.parse_args(argv)

    _quiet_scanner_logs()
    runs = max(args.runs, 3)

    cases: list[dict[str, Any]] = [
        _bench_core_scorer(runs),
        _bench_core_sqlite_datamanager(runs),
        _bench_core_web_api(runs),
    ]

    if args.e2e == "skip":
        reason = "--e2e skip"
        for mode in ("full_scan", "quick_scan"):
            cases.append(
                _skipped_bench(
                    label=f"e2e:run({mode}, {args.e2e_urls}urls)",
                    layer="e2e",
                    unit="urls/s",
                    work_units=args.e2e_urls,
                    runs=runs,
                    threshold_rate=0.2,
                    warn_drop_pct=-25.0,
                    reason=reason,
                )
            )
    else:
        available, err = _check_chromium_available()
        if not available:
            if args.e2e == "always":
                print(f"ERROR: Playwright Chromium is required (--e2e always): {err}", file=sys.stderr)
                return 2
            for mode in ("full_scan", "quick_scan"):
                cases.append(
                    _skipped_bench(
                        label=f"e2e:run({mode}, {args.e2e_urls}urls)",
                        layer="e2e",
                        unit="urls/s",
                        work_units=args.e2e_urls,
                        runs=runs,
                        threshold_rate=0.2,
                        warn_drop_pct=-25.0,
                        reason="Chromium unavailable",
                    )
                )
        else:
            cases.append(_bench_e2e_run(runs, args.e2e_urls, warm_quick=False))
            cases.append(_bench_e2e_run(runs, args.e2e_urls, warm_quick=True))

    payload = {"cases": cases}
    args.json_out.parent.mkdir(parents=True, exist_ok=True)
    args.json_out.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
