"""2 層性能ベンチマーク（bench_python.py）および自動試験成績書生成（generate_test_report.py）の単体テスト。"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
from unittest.mock import AsyncMock, MagicMock, patch
import urllib.request

import pytest

from content_extractor.dom_treeSt import DOMTreeSt

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / ".github" / "scripts"
TEMPLATE_PATH = REPO_ROOT / "docs" / "test" / "TEMPLATE" / "test_report.template.md"


def _load_script(name: str, filename: str):
    path = SCRIPTS_DIR / filename
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def report_mod():
    return _load_script("wcm_generate_test_report", "generate_test_report.py")


@pytest.fixture(scope="module")
def bench_mod():
    return _load_script("wcm_bench_python", "bench_python.py")


def test_parse_junit_xml_counts_statuses(report_mod, tmp_path):
    xml_path = tmp_path / "junit.xml"
    xml_path.write_text(
        """<?xml version="1.0" encoding="utf-8"?>
<testsuites>
  <testsuite name="pytest" tests="4" failures="1" errors="1" skipped="1">
    <testcase classname="test.a" name="test_ok" time="0.123" />
    <testcase classname="test.a" name="test_fail" time="0.200">
      <failure message="AssertionError: bad value">trace</failure>
    </testcase>
    <testcase classname="test.a" name="test_err" time="0.050">
      <error message="RuntimeError: boom">trace</error>
    </testcase>
    <testcase classname="test.a" name="test_skip" time="0.001">
      <skipped message="no browser" />
    </testcase>
  </testsuite>
</testsuites>
""",
        encoding="utf-8",
    )

    cases, passed, failed, skipped = report_mod.parse_junit_xml(xml_path)
    assert len(cases) == 4
    assert (passed, failed, skipped) == (1, 2, 1)
    assert cases[1].message == "AssertionError: bad value"
    assert cases[2].status == "ERROR"


def test_format_bench_table_applies_layer_warn_thresholds_and_handles_skip(report_mod):
    bench = {
        "cases": [
            {
                "label": "core:scorer(2000_nodes)",
                "layer": "core",
                "unit": "pages/s",
                "median_rate": 80.0,
                "median_elapsed_ms": 125.0,
                "py_peak_kb": 512.0,
                "threshold_rate": 5.0,
                "warn_drop_pct": -15.0,
                "threshold_met": True,
                "skipped": False,
            },
            {
                "label": "e2e:run(full_scan, 8urls)",
                "layer": "e2e",
                "unit": "urls/s",
                "median_rate": 1.6,
                "median_elapsed_ms": 5000.0,
                "py_peak_kb": 1024.0,
                "threshold_rate": 0.2,
                "warn_drop_pct": -25.0,
                "threshold_met": True,
                "skipped": False,
            },
            {
                "label": "e2e:run(quick_scan, 8urls)",
                "layer": "e2e",
                "unit": "urls/s",
                "median_rate": 0.0,
                "threshold_rate": 0.2,
                "skipped": True,
                "skip_reason": "Chromium unavailable",
            },
        ]
    }
    baseline = {
        "cases": [
            {"label": "core:scorer(2000_nodes)", "median_rate": 100.0, "skipped": False},
            {"label": "e2e:run(full_scan, 8urls)", "median_rate": 2.0, "skipped": False},
        ]
    }

    table, total, met, unmet, skipped, measured = report_mod.format_bench_table(bench, baseline)
    assert (total, met, unmet, skipped) == (3, 2, 0, 1)
    assert len(measured) == 2
    # core は -20.00% <= -15% のため (注意) が付く
    assert "-20.00% (注意)" in table
    # e2e は -20.00% > -25% のため注意フラグは付かない
    assert "| -20.00% | elapsed=5000.0ms" in table
    assert "**SKIP**" in table


def test_generate_report_preserves_existing_baseline_entries_and_passes_validate_docs(report_mod, tmp_path):
    validate_mod = _load_script("wcm_validate_docs", "validate_docs.py")

    xml_path = tmp_path / "junit.xml"
    xml_path.write_text(
        '<?xml version="1.0" encoding="utf-8"?>'
        '<testsuite tests="1"><testcase classname="t" name="ok" time="0.1"/></testsuite>',
        encoding="utf-8",
    )
    bench_path = tmp_path / "bench.json"
    bench_path.write_text(
        json.dumps(
            {
                "cases": [
                    {
                        "label": "core:scorer(2000_nodes)",
                        "layer": "core",
                        "unit": "pages/s",
                        "median_rate": 42.0,
                        "median_elapsed_ms": 238.0,
                        "py_peak_kb": 400.0,
                        "threshold_rate": 5.0,
                        "warn_drop_pct": -15.0,
                        "threshold_met": True,
                        "skipped": False,
                    },
                    {
                        "label": "e2e:run(full_scan, 8urls)",
                        "layer": "e2e",
                        "unit": "urls/s",
                        "median_rate": 0.0,
                        "threshold_rate": 0.2,
                        "skipped": True,
                        "skip_reason": "--e2e skip",
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    baseline_path = tmp_path / "baseline.json"
    baseline_path.write_text(
        json.dumps(
            {
                "updated_at": "2026-12-10 00:00:00 UTC",
                "git_sha": "abc123",
                "cases": [
                    {
                        "label": "e2e:run(full_scan, 8urls)",
                        "layer": "e2e",
                        "unit": "urls/s",
                        "median_rate": 2.5,
                        "skipped": False,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    docs_root = tmp_path / "docs"
    (docs_root / "design").mkdir(parents=True)
    (docs_root / "test").mkdir(parents=True)
    (docs_root / "README.md").write_text("# dummy\n", encoding="utf-8")
    (docs_root / "design" / "WCM-BD-001_基本設計書.md").write_text("# bd\n", encoding="utf-8")
    (docs_root / "design" / "WCM-DD-001_詳細設計書.md").write_text("# dd\n", encoding="utf-8")
    (docs_root / "test" / "test_design_content_extractor.md").write_text("# td\n", encoding="utf-8")

    out_path = docs_root / "test" / "WCM-TEST-001_自動試験成績書.md"
    summary_path = tmp_path / "summary.md"
    rc = report_mod.main(
        [
            "--template",
            str(TEMPLATE_PATH),
            "--output",
            str(out_path),
            "--pytest-xml",
            str(xml_path),
            "--bench-json",
            str(bench_path),
            "--baseline-json",
            str(baseline_path),
            "--summary-out",
            str(summary_path),
            "--update-baseline",
        ]
    )
    assert rc == 0
    rendered = out_path.read_text(encoding="utf-8")
    assert "**PASS**" in rendered
    assert "`core:scorer(2000_nodes)`" in rendered
    assert summary_path.read_text(encoding="utf-8").strip() == rendered.strip()

    # validate_docs.py の検査にエラー 0 件で合格すること
    result = validate_mod.Result()
    validate_mod.validate_file(out_path, result)
    assert result.errors == []

    updated_baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    labels = {c["label"]: c for c in updated_baseline["cases"]}
    assert set(labels) == {"core:scorer(2000_nodes)", "e2e:run(full_scan, 8urls)"}
    assert labels["core:scorer(2000_nodes)"]["median_rate"] == 42.0


def test_bench_python_requires_chromium_when_e2e_always(bench_mod, tmp_path):
    out_json = tmp_path / "bench.json"
    with patch.object(bench_mod, "_check_chromium_available", return_value=(False, "missing")):
        rc = bench_mod.main(["--json-out", str(out_json), "--e2e", "always"])
    assert rc == 2
    assert not out_json.exists()


def test_bench_python_runs_core_scorer_and_skips_e2e_when_requested(bench_mod, tmp_path):
    res = bench_mod._bench_core_scorer(runs=1)
    assert res["layer"] == "core"
    assert res["skipped"] is False
    assert res["median_rate"] > 0

    out_json = tmp_path / "bench.json"
    with (
        patch.object(bench_mod, "_bench_core_sqlite_datamanager", return_value=res),
        patch.object(bench_mod, "_bench_core_web_api", return_value=res),
    ):
        rc = bench_mod.main(["--json-out", str(out_json), "--runs", "1", "--e2e", "skip"])
    assert rc == 0
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert len(payload["cases"]) == 5
    assert [c["skipped"] for c in payload["cases"][-2:]] == [True, True]


def test_bench_python_e2e_harness_full_and_quick_scan_end_to_end(bench_mod):
    class _FakePlaywrightCM:
        async def __aenter__(self):
            browser = MagicMock()
            browser.close = AsyncMock()
            pw = MagicMock()
            pw.chromium.launch = AsyncMock(return_value=browser)
            return pw

        async def __aexit__(self, exc_type, exc, tb):
            return False

    async def _fake_extract(url, _browser, **_kwargs):
        with urllib.request.urlopen(url, timeout=5) as resp:
            html = resp.read().decode("utf-8")
        assert "ベンチマークページ" in html
        node = DOMTreeSt(
            links=[f"{url}#article-0", f"{url}#article-1"],
            css_selector_list=["main"],
            web_type="plane",
        )
        node.url = url
        return node

    with (
        patch("scanner.runner.async_playwright", return_value=_FakePlaywrightCM()),
        patch("scanner.worker.extract_main_content", side_effect=_fake_extract),
        patch("scanner.worker.quick_extract_content", side_effect=_fake_extract),
    ):
        full_res = bench_mod._bench_e2e_run(runs=1, url_count=3, warm_quick=False)
        quick_res = bench_mod._bench_e2e_run(runs=1, url_count=3, warm_quick=True)

    assert full_res["layer"] == "e2e"
    assert full_res["skipped"] is False
    assert full_res["median_rate"] > 0
    assert quick_res["layer"] == "e2e"
    assert quick_res["skipped"] is False
    assert quick_res["median_rate"] > 0
