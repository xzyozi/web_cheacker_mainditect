---
title: "自動試験成績書（CI / ローカル自動生成）"
document_type: "test_plan_report"
document_number: "WCM-TEST-001"
document_role: "evidence"
ssot_scope: "test_evidence"
status: "approved"
version: "1.0"
created_at: "2026-12-11"
updated_at: "2026-12-11"
author: "xzyozi"
owner: "xzyozi"
purpose: "CI およびローカル検証で計測した pytest 結果と 2 層性能ベンチマーク実測値・前回比を自動集計し、転記漏れのない試験成績書として記録するため"
related_documents:
  - "ドキュメントガバナンス（相対パス: ../../README.md）"
  - "基本設計書（相対パス: ../../design/WCM-BD-001_基本設計書.md）"
  - "詳細設計書（相対パス: ../../design/WCM-DD-001_詳細設計書.md）"
  - "コンテンツ抽出テスト設計書（相対パス: ../test_design_content_extractor.md）"
---

# 自動試験成績書（`WCM-TEST-001`）

> 本ファイルは `.github/scripts/generate_test_report.py` により自動生成されます。**手動で直接編集しないでください**（文面・構成の変更は `docs/test/TEMPLATE/test_report.template.md` を編集してください）。

---

## 1. 実行メタ情報・総合判定

| 項目 | 値 |
| :--- | :--- |
| **総合判定** | **{{OVERALL_STATUS}}** |
| **実行日時 (UTC / JST)** | `{{RUN_TIMESTAMP}}` |
| **対象ブランチ / タグ** | `{{GIT_REF}}` |
| **対象リビジョン** | `{{GIT_SHA}}` |
| **実行環境 (OS / CPU)** | `{{OS_INFO}}` |
| **ツールチェーン** | `{{TOOLCHAIN_INFO}}` |

---

## 2. テスト・ベンチマークサマリー

| カテゴリ | 総数 / 計測数 | 成功 / 達成 | 失敗 / スキップ | 判定 |
| :--- | :---: | :---: | :---: | :---: |
| **Python テスト（`pytest`）** | {{PY_TOTAL}} | {{PY_PASSED}} | {{PY_FAILED}} / {{PY_SKIPPED}} | {{PY_STATUS}} |
| **性能測定（`run` E2E 主軸 + コア単体補助）** | {{BENCH_TOTAL}} | {{BENCH_MET}} | {{BENCH_UNMET}} / {{BENCH_SKIPPED}} | {{BENCH_STATUS}} |

---

## 3. 性能測定結果（閾値判定・前回ベースライン比較）

{{BENCH_TABLE}}

---

## 4. テスト詳細（折りたたみ明細）

### 4.1 失敗・閾値未達ケース抜粋

{{FAILURE_EXTRACT}}

### 4.2 Python テストケース別結果（JUnit XML）

{{PY_DETAILS}}
