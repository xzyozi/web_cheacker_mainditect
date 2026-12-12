#!/usr/bin/env python3
"""JUnit XML と 2 層ベンチマーク JSON を集計し、自動試験成績書（WCM-TEST-001）を生成する。"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import platform
import re
import subprocess
from typing import Any
import xml.etree.ElementTree as ET


@dataclass
class PyTestCase:
    classname: str
    name: str
    time_s: float
    status: str  # PASSED | FAILED | ERROR | SKIPPED
    message: str = ""


def _run_cmd(args: list[str]) -> str:
    try:
        out = subprocess.check_output(args, stderr=subprocess.DEVNULL, text=True)
        return out.strip()
    except Exception:  # noqa: BLE001
        return "unknown"


def collect_metadata() -> dict[str, str]:
    now_utc = datetime.now(timezone.utc)
    now_jst = now_utc.astimezone(timezone(timedelta(hours=9)))
    git_sha = os.environ.get("GITHUB_SHA") or _run_cmd(["git", "rev-parse", "--short=12", "HEAD"])
    if len(git_sha) > 12:
        git_sha = git_sha[:12]
    git_ref = os.environ.get("GITHUB_REF_NAME") or _run_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"])
    py_ver = f"Python {platform.python_version()}"
    os_info = f"{platform.system()} {platform.release()} ({platform.machine()})"
    cpu_cnt = os.cpu_count() or 0
    if cpu_cnt > 0:
        os_info = f"{os_info}, {cpu_cnt} vCPU"
    return {
        "RUN_DATE": now_jst.strftime("%Y-%m-%d"),
        "RUN_TIMESTAMP": f"{now_utc.strftime('%Y-%m-%d %H:%M:%S UTC')} / {now_jst.strftime('%Y-%m-%d %H:%M:%S JST')}",
        "GIT_REF": git_ref,
        "GIT_SHA": git_sha,
        "OS_INFO": os_info,
        "TOOLCHAIN_INFO": py_ver,
    }


def parse_junit_xml(path: Path | None) -> tuple[list[PyTestCase], int, int, int]:
    if path is None or not path.exists():
        return ([], 0, 0, 0)
    tree = ET.parse(path)
    root = tree.getroot()
    cases: list[PyTestCase] = []
    for tc in root.iter("testcase"):
        classname = tc.attrib.get("classname", "")
        name = tc.attrib.get("name", "")
        time_s = float(tc.attrib.get("time", "0") or "0")
        failure = tc.find("failure")
        error = tc.find("error")
        skipped = tc.find("skipped")
        if failure is not None:
            status = "FAILED"
            msg = failure.attrib.get("message", "")
        elif error is not None:
            status = "ERROR"
            msg = error.attrib.get("message", "")
        elif skipped is not None:
            status = "SKIPPED"
            msg = skipped.attrib.get("message", "")
        else:
            status = "PASSED"
            msg = ""
        cases.append(PyTestCase(classname=classname, name=name, time_s=time_s, status=status, message=msg))
    passed_count = sum(1 for c in cases if c.status == "PASSED")
    failed_count = sum(1 for c in cases if c.status in ("FAILED", "ERROR"))
    skipped_count = sum(1 for c in cases if c.status == "SKIPPED")
    return (cases, passed_count, failed_count, skipped_count)


def load_json_opt(path: Path | None) -> dict[str, Any] | None:
    if path is None or not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else None


def format_bench_table(
    bench: dict[str, Any] | None,
    baseline: dict[str, Any] | None,
) -> tuple[str, int, int, int, int, list[dict[str, Any]]]:
    cases = list(bench.get("cases", [])) if bench else []
    if not cases:
        return ("_ベンチマーク結果はありません。_", 0, 0, 0, 0, [])

    base_map: dict[str, dict[str, Any]] = {}
    if baseline and isinstance(baseline.get("cases"), list):
        for entry in baseline["cases"]:
            if isinstance(entry, dict) and not entry.get("skipped"):
                base_map[str(entry["label"])] = entry

    lines = [
        "| 層 | ケース | 閾値 | 今回実測 (median) | 前回基準 | 前回比 | 計測詳細 (elapsed / py_peak) | 判定 |",
        "| :---: | :--- | :---: | :---: | :---: | :---: | :--- | :---: |",
    ]
    total = 0
    met = 0
    unmet = 0
    skipped = 0
    measured_cases: list[dict[str, Any]] = []

    for c in cases:
        total += 1
        label = str(c["label"])
        layer = str(c.get("layer", "core"))
        unit = str(c.get("unit", "ops/s"))
        threshold = float(c.get("threshold_rate", 0.0))
        warn_drop_pct = float(c.get("warn_drop_pct", -15.0))

        if c.get("skipped"):
            skipped += 1
            reason = str(c.get("skip_reason", "skipped"))
            lines.append(f"| `{layer}` | `{label}` | `>= {threshold:,.2f} {unit}` | - | - | - | {reason} | **SKIP** |")
            continue

        val = float(c["median_rate"])
        ok = bool(c.get("threshold_met", val >= threshold))
        if ok:
            met += 1
            judge = "PASS"
        else:
            unmet += 1
            judge = "FAIL"

        prev_entry = base_map.get(label)
        if prev_entry is not None and float(prev_entry.get("median_rate", 0.0)) > 0:
            prev = float(prev_entry["median_rate"])
            diff_pct = ((val - prev) / prev) * 100.0
            prev_str = f"{prev:,.2f} {unit}"
            diff_str = f"{diff_pct:+.2f}%"
            if diff_pct <= warn_drop_pct:
                diff_str = f"{diff_str} (注意)"
        else:
            prev_str = "-"
            diff_str = "-"

        note = f"elapsed={c.get('median_elapsed_ms', '-')}ms, py_peak={c.get('py_peak_kb', '-')}KB"
        lines.append(
            f"| `{layer}` | `{label}` | `>= {threshold:,.2f} {unit}` | **{val:,.2f} {unit}** | "
            f"{prev_str} | {diff_str} | {note} | **{judge}** |"
        )
        measured_cases.append(c)

    return ("\n".join(lines), total, met, unmet, skipped, measured_cases)


def format_py_details(cases: list[PyTestCase]) -> str:
    if not cases:
        return "_Python テスト結果はありません。_"
    rows = [
        "<details>",
        f"<summary>Python テスト全 {len(cases)} 件明細（クリックで展開）</summary>",
        "",
        "| テスト名 | 所要時間 (s) | 結果 |",
        "| :--- | :---: | :---: |",
    ]
    for c in cases:
        full_name = f"{c.classname}::{c.name}" if c.classname else c.name
        rows.append(f"| `{full_name}` | {c.time_s:.3f} | **{c.status}** |")
    rows.extend(["", "</details>"])
    return "\n".join(rows)


def format_failures(py_cases: list[PyTestCase], bench_cases: list[dict[str, Any]]) -> str:
    failed_py = [c for c in py_cases if c.status in ("FAILED", "ERROR")]
    failed_bench = [c for c in bench_cases if not c.get("skipped") and not c.get("threshold_met", True)]
    if not failed_py and not failed_bench:
        return "失敗ケース・閾値未達ケースはありません（すべて **PASS**）。"
    lines = ["以下の失敗・未達が検出されました：", ""]
    for bc in failed_bench:
        unit = bc.get("unit", "ops/s")
        lines.append(
            f"- **ベンチマーク閾値未達**: `{bc['label']}` ({bc['median_rate']} {unit} < {bc['threshold_rate']})"
        )
    for pc in failed_py:
        lines.append(f"- **Python テスト失敗**: `{pc.classname}::{pc.name}` ({pc.message})")
    return "\n".join(lines)


def _merge_baseline_cases(
    existing: dict[str, Any] | None,
    measured_cases: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    if existing and isinstance(existing.get("cases"), list):
        for item in existing["cases"]:
            if isinstance(item, dict) and not item.get("skipped") and "label" in item:
                merged[str(item["label"])] = item
    for item in measured_cases:
        if not item.get("skipped") and "label" in item:
            merged[str(item["label"])] = item
    return list(merged.values())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="自動試験成績書（WCM-TEST-001）生成スクリプト")
    parser.add_argument("--template", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--pytest-xml", type=Path, default=None)
    parser.add_argument("--bench-json", type=Path, default=None)
    parser.add_argument("--baseline-json", type=Path, default=None)
    parser.add_argument("--update-baseline", action="store_true")
    parser.add_argument("--summary-out", type=Path, default=None)
    parser.add_argument("--version", default="1.0")
    args = parser.parse_args(argv)

    meta = collect_metadata()
    py_cases, py_pass, py_fail, py_skip = parse_junit_xml(args.pytest_xml)
    bench = load_json_opt(args.bench_json)
    baseline = load_json_opt(args.baseline_json)

    bench_table, b_total, b_met, b_unmet, b_skip, measured_cases = format_bench_table(bench, baseline)
    raw_bench_cases = list(bench.get("cases", [])) if bench else []

    py_total = py_pass + py_fail + py_skip
    py_status = "PASS" if (py_total > 0 and py_fail == 0) else ("N/A" if py_total == 0 else "FAIL")
    bench_status = "PASS" if (b_total > 0 and b_unmet == 0) else ("N/A" if b_total == 0 else "FAIL")
    overall = "PASS" if (py_fail == 0 and b_unmet == 0 and (py_total + b_total) > 0) else "FAIL"

    replacements = {
        "REPORT_VERSION": args.version,
        "OVERALL_STATUS": overall,
        "PY_TOTAL": str(py_total),
        "PY_PASSED": str(py_pass),
        "PY_FAILED": str(py_fail),
        "PY_SKIPPED": str(py_skip),
        "PY_STATUS": py_status,
        "BENCH_TOTAL": str(b_total),
        "BENCH_MET": str(b_met),
        "BENCH_UNMET": str(b_unmet),
        "BENCH_SKIPPED": str(b_skip),
        "BENCH_STATUS": bench_status,
        "BENCH_TABLE": bench_table,
        "FAILURE_EXTRACT": format_failures(py_cases, raw_bench_cases),
        "PY_DETAILS": format_py_details(py_cases),
        **meta,
    }

    content = args.template.read_text(encoding="utf-8")
    content = re.sub(r'^version:\s*"[^"]+"', f'version: "{args.version}"', content, flags=re.MULTILINE)
    content = re.sub(r'^updated_at:\s*"[^"]+"', f'updated_at: "{meta["RUN_DATE"]}"', content, flags=re.MULTILINE)
    content = content.replace("相対パス: ../../", "相対パス: ../")
    content = content.replace(
        "相対パス: ../test_design_content_extractor.md",
        "相対パス: ./test_design_content_extractor.md",
    )
    for key, value in replacements.items():
        content = content.replace(f"{{{{{key}}}}}", value)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(content, encoding="utf-8", newline="\n")

    if args.summary_out is not None:
        with args.summary_out.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(content + "\n")

    if args.update_baseline and args.baseline_json is not None and measured_cases and b_unmet == 0:
        args.baseline_json.parent.mkdir(parents=True, exist_ok=True)
        baseline_payload = {
            "updated_at": meta["RUN_TIMESTAMP"],
            "git_sha": meta["GIT_SHA"],
            "cases": _merge_baseline_cases(baseline, measured_cases),
        }
        args.baseline_json.write_text(
            json.dumps(baseline_payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
            newline="\n",
        )

    return 0 if overall == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
