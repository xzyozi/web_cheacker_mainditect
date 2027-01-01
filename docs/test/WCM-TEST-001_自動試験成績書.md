---
title: "自動試験成績書（CI / ローカル自動生成）"
document_type: "test_plan_report"
document_number: "WCM-TEST-001"
document_role: "evidence"
ssot_scope: "test_evidence"
status: "approved"
version: "1.0"
created_at: "2026-12-11"
updated_at: "2027-01-01"
author: "xzyozi"
owner: "xzyozi"
purpose: "CI およびローカル検証で計測した pytest 結果と 2 層性能ベンチマーク実測値・前回比を自動集計し、転記漏れのない試験成績書として記録するため"
related_documents:
  - "ドキュメントガバナンス（相対パス: ../README.md）"
  - "基本設計書（相対パス: ../design/WCM-BD-001_基本設計書.md）"
  - "詳細設計書（相対パス: ../design/WCM-DD-001_詳細設計書.md）"
  - "コンテンツ抽出テスト設計書（相対パス: ./test_design_content_extractor.md）"
---

# 自動試験成績書（`WCM-TEST-001`）

> 本ファイルは `.github/scripts/generate_test_report.py` により自動生成されます。**手動で直接編集しないでください**（文面・構成の変更は `docs/test/TEMPLATE/test_report.template.md` を編集してください）。

---

## 1. 実行メタ情報・総合判定

| 項目 | 値 |
| :--- | :--- |
| **総合判定** | **PASS** |
| **実行日時 (UTC / JST)** | `2027-01-01 00:40:01 UTC / 2027-01-01 09:40:01 JST` |
| **対象ブランチ / タグ** | `develop` |
| **対象リビジョン** | `a5bb25a194ee` |
| **実行環境 (OS / CPU)** | `Linux 7.0.0-1024-azure (x86_64), 4 vCPU` |
| **ツールチェーン** | `Python 3.12.16` |

---

## 2. テスト・ベンチマークサマリー

| カテゴリ | 総数 / 計測数 | 成功 / 達成 | 失敗 / スキップ | 判定 |
| :--- | :---: | :---: | :---: | :---: |
| **Python テスト（`pytest`）** | 706 | 706 | 0 / 0 | PASS |
| **性能測定（`run` E2E 主軸 + コア単体補助）** | 5 | 5 | 0 / 0 | PASS |

---

## 3. 性能測定結果（閾値判定・前回ベースライン比較）

| 層 | ケース | 閾値 | 今回実測 (median) | 前回基準 | 前回比 | 計測詳細 (elapsed / py_peak) | 判定 |
| :---: | :--- | :---: | :---: | :---: | :---: | :--- | :---: |
| `core` | `core:scorer(2000_nodes)` | `>= 0.10 pages/s` | **0.35 pages/s** | 0.47 pages/s | -25.53% (注意) | elapsed=2832.69ms, py_peak=1597.14KB | **PASS** |
| `core` | `core:sqlite_datamanager(500_urls)` | `>= 100.00 urls/s` | **719.05 urls/s** | 1,138.08 urls/s | -36.82% (注意) | elapsed=695.36ms, py_peak=912.99KB | **PASS** |
| `core` | `core:web_api(160_reqs)` | `>= 50.00 req/s` | **406.59 req/s** | 572.98 req/s | -29.04% (注意) | elapsed=393.52ms, py_peak=1150.01KB | **PASS** |
| `e2e` | `e2e:run(full_scan, 8urls)` | `>= 0.20 urls/s` | **1.22 urls/s** | 1.27 urls/s | -3.94% | elapsed=6544.52ms, py_peak=1673.12KB | **PASS** |
| `e2e` | `e2e:run(quick_scan, 8urls)` | `>= 0.20 urls/s` | **5.99 urls/s** | 7.38 urls/s | -18.83% | elapsed=1334.53ms, py_peak=1223.52KB | **PASS** |

---

## 4. テスト詳細（折りたたみ明細）

### 4.1 失敗・閾値未達ケース抜粋

失敗ケース・閾値未達ケースはありません（すべて **PASS**）。

### 4.2 Python テストケース別結果（JUnit XML）

<details>
<summary>Python テスト全 706 件明細（クリックで展開）</summary>

| テスト名 | 所要時間 (s) | 結果 |
| :--- | :---: | :---: |
| `test.test_admin_commands::test_exit_codes_are_distinct_and_reuse_existing_values` | 0.001 | **PASSED** |
| `test.test_admin_commands::test_invalid_profile_name_is_rejected_before_any_change[../x]` | 0.072 | **PASSED** |
| `test.test_admin_commands::test_invalid_profile_name_is_rejected_before_any_change[a b]` | 0.003 | **PASSED** |
| `test.test_admin_commands::test_invalid_profile_name_is_rejected_before_any_change[sample]` | 0.003 | **PASSED** |
| `test.test_admin_commands::test_invalid_profile_name_is_rejected_before_any_change[xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx]` | 0.003 | **PASSED** |
| `test.test_admin_commands::test_invalid_profile_name_is_rejected_before_any_change[]` | 0.003 | **PASSED** |
| `test.test_admin_commands::test_missing_profile_directory_is_not_found_for_url_and_config` | 0.011 | **PASSED** |
| `test.test_admin_commands::test_db_path_uses_option_then_environment_then_base_dir` | 0.541 | **PASSED** |
| `test.test_admin_commands::test_old_schema_db_is_refused_with_migration_exit_code` | 0.753 | **PASSED** |
| `test.test_admin_commands::test_url_add_list_delete` | 0.908 | **PASSED** |
| `test.test_admin_commands::test_url_add_duplicate_is_refused_and_invalid_is_rejected` | 0.531 | **PASSED** |
| `test.test_admin_commands::test_url_delete_missing_is_not_found` | 0.010 | **PASSED** |
| `test.test_admin_commands::test_url_commands_only_touch_the_given_profile` | 0.020 | **PASSED** |
| `test.test_admin_commands::test_url_list_imports_legacy_file_once_and_renames_it` | 0.011 | **PASSED** |
| `test.test_admin_commands::test_unreadable_legacy_url_file_exits_81` | 0.010 | **PASSED** |
| `test.test_admin_commands::test_config_show_defaults_and_json` | 0.016 | **PASSED** |
| `test.test_admin_commands::test_config_set_updates_items_across_sections_with_typed_values` | 0.018 | **PASSED** |
| `test.test_admin_commands::test_config_set_assigns_new_revisions_from_the_shared_sequence` | 0.017 | **PASSED** |
| `test.test_admin_commands::test_config_set_rejects_invalid_input_and_changes_nothing[scan.worker_threads=0]` | 0.010 | **PASSED** |
| `test.test_admin_commands::test_config_set_rejects_invalid_input_and_changes_nothing[scan.worker_threads=99]` | 0.009 | **PASSED** |
| `test.test_admin_commands::test_config_set_rejects_invalid_input_and_changes_nothing[scan.worker_threads=abc]` | 0.003 | **PASSED** |
| `test.test_admin_commands::test_config_set_rejects_invalid_input_and_changes_nothing[scan.worker_threads=1.5]` | 0.003 | **PASSED** |
| `test.test_admin_commands::test_config_set_rejects_invalid_input_and_changes_nothing[scan.timeout_per_url=nan]` | 0.009 | **PASSED** |
| `test.test_admin_commands::test_config_set_rejects_invalid_input_and_changes_nothing[notification.type=sms]` | 0.003 | **PASSED** |
| `test.test_admin_commands::test_config_set_rejects_invalid_input_and_changes_nothing[notification.notify_on_error=yes]` | 0.003 | **PASSED** |
| `test.test_admin_commands::test_config_set_rejects_invalid_input_and_changes_nothing[screenshot.enabled=1]` | 0.003 | **PASSED** |
| `test.test_admin_commands::test_config_set_rejects_invalid_input_and_changes_nothing[scan.unknown=1]` | 0.003 | **PASSED** |
| `test.test_admin_commands::test_config_set_rejects_invalid_input_and_changes_nothing[mail.type=email]` | 0.003 | **PASSED** |
| `test.test_admin_commands::test_config_set_rejects_invalid_input_and_changes_nothing[scan.worker_threads]` | 0.004 | **PASSED** |
| `test.test_admin_commands::test_config_set_rejects_invalid_input_and_changes_nothing[worker_threads=2]` | 0.003 | **PASSED** |
| `test.test_admin_commands::test_config_set_rejects_invalid_input_and_changes_nothing[=2]` | 0.003 | **PASSED** |
| `test.test_admin_commands::test_config_set_rejects_invalid_input_and_changes_nothing[.x=2]` | 0.003 | **PASSED** |
| `test.test_admin_commands::test_config_set_rejects_duplicate_item` | 0.003 | **PASSED** |
| `test.test_admin_commands::test_config_set_is_one_transaction_and_rolls_back_on_failure` | 0.008 | **PASSED** |
| `test.test_admin_commands::test_config_set_builds_on_common_config_value` | 0.017 | **PASSED** |
| `test.test_admin_commands::test_config_reset_returns_sections_to_common_and_keeps_rows_with_new_revisions` | 0.026 | **PASSED** |
| `test.test_admin_commands::test_config_reset_without_overrides_changes_nothing` | 0.020 | **PASSED** |
| `test.test_admin_commands::test_config_reset_rejects_unknown_section` | 0.003 | **PASSED** |
| `test.test_admin_commands::test_config_commands_import_legacy_config_before_changing` | 0.015 | **PASSED** |
| `test.test_admin_commands::test_delete_data_removes_data_keeps_revision_rows_and_does_not_rewind` | 0.043 | **PASSED** |
| `test.test_admin_commands::test_delete_data_works_without_profile_directory` | 0.014 | **PASSED** |
| `test.test_admin_commands::test_delete_data_refused_while_a_job_is_running` | 0.027 | **PASSED** |
| `test.test_admin_commands::test_delete_data_ignores_a_job_that_timed_out` | 0.036 | **PASSED** |
| `test.test_admin_commands::test_delete_data_declined_prompt_changes_nothing` | 0.040 | **PASSED** |
| `test.test_admin_commands::test_delete_data_accepted_prompt_deletes[y]` | 0.029 | **PASSED** |
| `test.test_admin_commands::test_delete_data_accepted_prompt_deletes[Y]` | 0.028 | **PASSED** |
| `test.test_admin_commands::test_delete_data_accepted_prompt_deletes[yes]` | 0.030 | **PASSED** |
| `test.test_admin_commands::test_delete_data_yes_skips_prompt` | 0.029 | **PASSED** |
| `test.test_admin_commands::test_delete_data_with_nothing_to_delete_does_not_prompt` | 0.008 | **PASSED** |
| `test.test_admin_commands::test_delete_data_warns_about_leftover_unimported_files` | 0.013 | **PASSED** |
| `test.test_admin_commands::test_job_cancel_marks_running_job_cancelled` | 0.012 | **PASSED** |
| `test.test_admin_commands::test_job_cancel_unknown_or_finished_job` | 0.017 | **PASSED** |
| `test.test_admin_commands::test_job_list_shows_ids_and_filters_by_profile` | 0.017 | **PASSED** |
| `test.test_admin_commands::test_migrate_passes_arguments_through_and_fills_db_and_base_dir` | 0.007 | **PASSED** |
| `test.test_admin_commands::test_migrate_runs_real_migrate_cli` | 0.012 | **PASSED** |
| `test.test_admin_commands::test_migrate_upgrades_old_db_and_other_commands_then_work` | 0.027 | **PASSED** |
| `test.test_admin_commands::test_export_writes_json_and_full_config_yaml` | 0.021 | **PASSED** |
| `test.test_admin_commands::test_export_of_an_unused_profile_writes_defaults_for_all_sections` | 0.010 | **PASSED** |
| `test.test_admin_commands::test_export_refuses_when_unimported_file_remains[config.yaml]` | 0.012 | **PASSED** |
| `test.test_admin_commands::test_export_refuses_when_unimported_file_remains[cheacker_url.json]` | 0.013 | **PASSED** |
| `test.test_admin_commands::test_export_allows_already_imported_files` | 0.015 | **PASSED** |
| `test.test_admin_commands::test_export_refuses_to_overwrite_without_force` | 0.017 | **PASSED** |
| `test.test_admin_commands::test_import_replaces_data_backs_up_and_assigns_new_revisions` | 0.028 | **PASSED** |
| `test.test_admin_commands::test_import_backup_holds_the_data_before_replacement` | 0.023 | **PASSED** |
| `test.test_admin_commands::test_import_declined_prompt_changes_nothing` | 0.023 | **PASSED** |
| `test.test_admin_commands::test_import_refused_while_a_job_is_running_without_backup_or_rename` | 0.014 | **PASSED** |
| `test.test_admin_commands::test_import_without_files_is_not_found` | 0.004 | **PASSED** |
| `test.test_admin_commands::test_import_unreadable_file_exits_81_and_changes_nothing` | 0.013 | **PASSED** |
| `test.test_admin_commands::test_import_with_only_config_file_keeps_urls` | 0.020 | **PASSED** |
| `test.test_admin_commands::test_import_with_only_url_file_keeps_config` | 0.017 | **PASSED** |
| `test.test_admin_commands::test_import_empty_url_file_clears_urls` | 0.015 | **PASSED** |
| `test.test_admin_commands::test_replace_profile_data_rolls_back_when_backup_fails` | 0.018 | **PASSED** |
| `test.test_admin_commands::test_replace_profile_data_requires_something_to_replace` | 0.006 | **PASSED** |
| `test.test_admin_commands::test_export_then_import_round_trip_restores_the_same_state` | 0.036 | **PASSED** |
| `test.test_admin_commands::test_missing_profile_option_is_an_argument_error` | 0.004 | **PASSED** |
| `test.test_admin_commands::test_no_command_is_an_argument_error` | 0.002 | **PASSED** |
| `test.test_app_config::test_load_app_config_prefers_imported_user_config` | 0.014 | **PASSED** |
| `test.test_app_config::test_load_app_config_falls_back_to_common_config` | 0.008 | **PASSED** |
| `test.test_app_config::test_load_app_config_resolves_each_section_separately` | 0.009 | **PASSED** |
| `test.test_app_config::test_load_app_config_warns_and_uses_empty_dict_when_neither_exists` | 0.006 | **PASSED** |
| `test.test_app_config::test_load_app_config_imports_empty_yaml_as_defaults` | 0.009 | **PASSED** |
| `test.test_app_config::test_invalid_yaml_is_refused_with_exit_code_81` | 0.006 | **PASSED** |
| `test.test_app_config::test_main_stops_before_scanning_when_config_is_unreadable` | 0.007 | **PASSED** |
| `test.test_app_config::test_cli_process_exits_with_81_for_unreadable_config` | 1.254 | **PASSED** |
| `test.test_app_config::test_send_resultmail_uses_fresh_empty_image_list_by_default` | 0.012 | **PASSED** |
| `test.test_app_config::test_null_notification_section_is_imported_and_disables_email` | 0.009 | **PASSED** |
| `test.test_app_config::test_notification_section_that_is_not_a_dict_is_refused[notification: 1\n]` | 0.006 | **PASSED** |
| `test.test_app_config::test_notification_section_that_is_not_a_dict_is_refused[notification: [a]\n]` | 0.006 | **PASSED** |
| `test.test_app_config::test_common_config_with_type_none_does_not_require_mail_yaml` | 0.007 | **PASSED** |
| `test.test_cli_job_ownership::test_direct_run_registers_a_cli_job_and_finishes_it_as_succeeded` | 0.045 | **PASSED** |
| `test.test_cli_job_ownership::test_job_id_from_the_environment_is_adopted_instead_of_creating_a_new_job` | 0.042 | **PASSED** |
| `test.test_cli_job_ownership::test_job_id_that_cannot_be_adopted_stops_with_exit_code_83_before_scanning` | 0.021 | **PASSED** |
| `test.test_cli_job_ownership::test_already_running_job_stops_with_exit_code_82_and_names_the_running_job` | 0.017 | **PASSED** |
| `test.test_cli_job_ownership::test_stale_job_of_the_same_profile_is_taken_over_by_a_direct_run` | 0.038 | **PASSED** |
| `test.test_cli_job_ownership::test_failure_marks_the_job_failed_with_a_reason_and_keeps_the_exception` | 0.027 | **PASSED** |
| `test.test_cli_job_ownership::test_keyboard_interrupt_marks_the_job_failed_as_interrupted` | 0.021 | **PASSED** |
| `test.test_cli_job_ownership::test_cancellation_marks_the_job_failed_as_interrupted` | 0.018 | **PASSED** |
| `test.test_cli_job_ownership::test_finishing_does_not_overwrite_a_job_that_was_already_failed` | 0.034 | **PASSED** |
| `test.test_cli_job_ownership::test_heartbeat_thread_touches_the_job_periodically_off_the_event_loop` | 0.067 | **PASSED** |
| `test.test_cli_job_ownership::test_heartbeat_keeps_running_when_touch_raises_temporarily` | 0.041 | **PASSED** |
| `test.test_cli_job_ownership::test_heartbeat_forces_exit_83_when_the_scan_does_not_stop_after_the_job_is_lost` | 0.071 | **PASSED** |
| `test.test_cli_job_ownership::test_heartbeat_does_not_force_exit_when_the_scan_stops_within_the_grace_period` | 0.021 | **PASSED** |
| `test.test_cli_job_ownership::test_cancelled_job_stops_the_scan_without_saving_or_mailing` | 0.032 | **PASSED** |
| `test.test_cli_job_ownership::test_save_raises_job_lost_and_writes_nothing_when_the_job_was_cancelled_before_saving` | 0.028 | **PASSED** |
| `test.test_cli_job_ownership::test_mail_is_not_sent_when_the_job_is_no_longer_running_just_before_sending` | 0.034 | **PASSED** |
| `test.test_cli_job_ownership::test_error_mail_is_not_sent_when_the_job_is_lost_after_the_update_mail` | 0.030 | **PASSED** |
| `test.test_cli_job_ownership::test_cli_process_exits_with_82_when_a_scan_is_already_running` | 1.262 | **PASSED** |
| `test.test_cli_job_ownership::test_cli_process_exits_with_83_when_the_job_id_cannot_be_adopted` | 1.253 | **PASSED** |
| `test.test_core::test_extract_main_content_refinement_loop` | 0.007 | **PASSED** |
| `test.test_core::test_extract_main_content_robots_disallowed` | 0.002 | **PASSED** |
| `test.test_core::test_quick_extract_content_robots_disallowed` | 0.002 | **PASSED** |
| `test.test_core::test_quick_and_full_scan_share_robots_cache` | 0.025 | **PASSED** |
| `test.test_core::test_extract_main_content_setup_page_fails` | 0.002 | **PASSED** |
| `test.test_core::test_extract_main_content_make_tree_fails` | 0.003 | **PASSED** |
| `test.test_core::test_extract_main_content_no_candidates` | 0.005 | **PASSED** |
| `test.test_core::test_extract_main_content_recursive_call` | 0.004 | **PASSED** |
| `test.test_core::test_extract_main_content_rescore_no_improvement` | 0.004 | **PASSED** |
| `test.test_core::test_extract_main_content_selector_generation` | 0.006 | **PASSED** |
| `test.test_core::test_extract_main_content_max_loop_limits_candidates_to_final_descendants` | 0.005 | **PASSED** |
| `test.test_core.TestEscapeCssSelectorColons::test_standard_tailwind_class` | 0.000 | **PASSED** |
| `test.test_core.TestEscapeCssSelectorColons::test_multiple_colons_in_class_name` | 0.000 | **PASSED** |
| `test.test_core.TestEscapeCssSelectorColons::test_no_colons_in_selector` | 0.000 | **PASSED** |
| `test.test_core.TestEscapeCssSelectorColons::test_pseudo_class_colon_not_escaped` | 0.000 | **PASSED** |
| `test.test_core.TestEscapeCssSelectorColons::test_already_escaped_colon` | 0.000 | **PASSED** |
| `test.test_core.TestEscapeCssSelectorColons::test_complex_selector_combination` | 0.000 | **PASSED** |
| `test.test_core::test_extract_main_content_playwright_error_returns_none` | 0.004 | **PASSED** |
| `test.test_core::test_extract_main_content_reraises_unexpected_exception` | 0.003 | **PASSED** |
| `test.test_core::test_quick_extract_content_playwright_error_returns_none` | 0.003 | **PASSED** |
| `test.test_core::test_quick_extract_content_reraises_unexpected_exception` | 0.004 | **PASSED** |
| `test.test_core::test_quick_extract_content_new_page_playwright_error_closes_context` | 0.003 | **PASSED** |
| `test.test_core::test_quick_extract_content_new_page_unexpected_error_closes_context` | 0.003 | **PASSED** |
| `test.test_core::test_extract_main_content_closes_page_before_recursion` | 0.004 | **PASSED** |
| `test.test_core::test_extract_main_content_no_double_close_when_recursive_call_raises` | 0.005 | **PASSED** |
| `test.test_core::test_quick_extract_content_delegates_non_quickscan_types_to_full_scan[page_changer]` | 0.002 | **PASSED** |
| `test.test_core::test_quick_extract_content_delegates_non_quickscan_types_to_full_scan[not_quickscan]` | 0.003 | **PASSED** |
| `test.test_core::test_quick_extract_content_falls_back_on_invalid_selector_playwright_error` | 0.003 | **PASSED** |
| `test.test_core::test_quick_extract_content_returns_none_when_all_selectors_raise_playwright_error` | 0.003 | **PASSED** |
| `test.test_core::test_extract_main_content_merges_arg_webtype_priority_and_sets_primary_selector` | 0.006 | **PASSED** |
| `test.test_core::test_extract_main_content_handles_timeout_http_and_os_errors` | 0.004 | **PASSED** |
| `test.test_core::test_extract_main_content_returns_none_when_find_candidates_is_empty` | 0.005 | **PASSED** |
| `test.test_core::test_quick_extract_empty_selectors_and_goto_timeout` | 0.003 | **PASSED** |
| `test.test_core::test_standalone_scan_wrappers_launch_and_close_browser` | 0.003 | **PASSED** |
| `test.test_create_shortcut::test_bat_content_has_no_control_characters` | 0.000 | **PASSED** |
| `test.test_create_shortcut::test_bat_content_contains_expected_windows_paths` | 0.000 | **PASSED** |
| `test.test_create_shortcut::test_create_shortcut_writes_valid_bat_file` | 0.001 | **PASSED** |
| `test.test_dom_utils::test_flatten_dom_tree_single_node` | 0.000 | **PASSED** |
| `test.test_dom_utils::test_flatten_dom_tree_simple_tree` | 0.000 | **PASSED** |
| `test.test_dom_utils::test_flatten_dom_tree_complex_tree` | 0.000 | **PASSED** |
| `test.test_dom_utils::test_flatten_dom_tree_empty_children` | 0.000 | **PASSED** |
| `test.test_dom_utils::test_rescore_main_content_with_children_type_error` | 0.000 | **PASSED** |
| `test.test_dom_utils::test_rescore_main_content_with_children_basic_rescoring` | 0.001 | **PASSED** |
| `test.test_dom_utils::test_rescore_main_content_with_children_no_children` | 0.001 | **PASSED** |
| `test.test_dom_utils::test_rescore_main_content_with_children_empty_flattened_list` | 0.001 | **PASSED** |
| `test.test_file_handler::test_save_json` | 0.002 | **PASSED** |
| `test.test_file_handler::test_save_json_sanitizes_port_in_url` | 0.001 | **PASSED** |
| `test.test_integration_extract::test_full_scan_extracts_article_links_only` | 4.116 | **PASSED** |
| `test.test_integration_extract::test_quick_scan_reuses_selector_from_full_scan` | 3.503 | **PASSED** |
| `test.test_integration_extract::test_quick_scan_detects_changed_links` | 3.521 | **PASSED** |
| `test.test_integration_extract::test_saved_primary_selector_matches_exactly_one_element` | 3.490 | **PASSED** |
| `test.test_integration_extract::test_saved_primary_selector_matches_exactly_one_element_on_scrolled_page` | 3.504 | **PASSED** |
| `test.test_integration_extract::test_ensure_unique_selector_matches_scrolled_element_from_make_tree` | 0.917 | **PASSED** |
| `test.test_integration_extract::test_robots_txt_disallow_blocks_full_and_quick_scan` | 0.863 | **PASSED** |
| `test.test_integration_extract::test_make_tree_batch_js_skips_hidden_and_supports_single_node_mode` | 0.976 | **PASSED** |
| `test.test_launcher::test_parse_env_file_strips_bom_comments_and_matching_quotes` | 0.001 | **PASSED** |
| `test.test_launcher::test_load_env_merges_dotenv_and_server_env_without_overriding_explicit_env` | 0.001 | **PASSED** |
| `test.test_launcher::test_load_env_raises_when_explicit_wcm_env_file_is_missing` | 0.001 | **PASSED** |
| `test.test_launcher::test_build_command_enforces_fail_closed_auth_for_web_except_help` | 0.001 | **PASSED** |
| `test.test_launcher::test_build_command_applies_host_port_env_defaults_unless_overridden` | 0.001 | **PASSED** |
| `test.test_launcher::test_build_command_scan_and_migrate` | 0.001 | **PASSED** |
| `test.test_mail_send::test_connects_with_starttls_then_logs_in_and_sends` | 0.003 | **PASSED** |
| `test.test_mail_send::test_html_body_is_sent_with_requested_type` | 0.003 | **PASSED** |
| `test.test_mail_send::test_images_get_content_id_by_list_index_and_missing_entries_are_skipped` | 0.003 | **PASSED** |
| `test.test_mail_send::test_no_images_attaches_only_the_body` | 0.002 | **PASSED** |
| `test.test_mail_send::test_login_failure_propagates_and_nothing_is_sent` | 0.002 | **PASSED** |
| `test.test_mail_send::test_sendmail_failure_closes_smtp_connection` | 0.002 | **PASSED** |
| `test.test_make_tree::test_make_tree_basic_dom_structure_single_evaluate` | 0.002 | **PASSED** |
| `test.test_make_tree::test_make_tree_extracts_links` | 0.001 | **PASSED** |
| `test.test_make_tree::test_make_tree_include_children_false_passes_flag` | 0.001 | **PASSED** |
| `test.test_make_tree::test_make_tree_selector_parameter` | 0.001 | **PASSED** |
| `test.test_make_tree::test_make_tree_root_element_not_found_returns_none` | 0.003 | **PASSED** |
| `test.test_make_tree::test_make_tree_wait_for_load_true` | 0.001 | **PASSED** |
| `test.test_make_tree::test_make_tree_wait_for_load_false` | 0.001 | **PASSED** |
| `test.test_make_tree::test_make_tree_networkidle_timeout_continues` | 0.001 | **PASSED** |
| `test.test_make_tree::test_make_tree_playwright_error_returns_none` | 0.001 | **PASSED** |
| `test.test_make_tree::test_make_tree_reraises_unexpected_exception` | 0.002 | **PASSED** |
| `test.test_make_tree::test_make_css_selector_with_id` | 0.000 | **PASSED** |
| `test.test_make_tree::test_make_css_selector_with_classes_only` | 0.000 | **PASSED** |
| `test.test_make_tree::test_make_css_selector_with_tag_only` | 0.000 | **PASSED** |
| `test.test_make_tree::test_make_css_selector_with_id_and_classes` | 0.000 | **PASSED** |
| `test.test_make_tree::test_make_css_selector_empty_properties` | 0.000 | **PASSED** |
| `test.test_make_tree::test_make_css_selector_missing_tag` | 0.000 | **PASSED** |
| `test.test_make_tree::test_make_css_selector_empty_tag_and_id` | 0.000 | **PASSED** |
| `test.test_make_tree::test_make_css_selector_class_with_multiple_spaces` | 0.000 | **PASSED** |
| `test.test_make_tree::test_make_css_selector_no_class_attribute` | 0.000 | **PASSED** |
| `test.test_make_tree::test_escape_css_identifier[main-main]` | 0.000 | **PASSED** |
| `test.test_make_tree::test_escape_css_identifier[_x-_x]` | 0.000 | **PASSED** |
| `test.test_make_tree::test_escape_css_identifier[md:px-4-md\\:px-4]` | 0.000 | **PASSED** |
| `test.test_make_tree::test_escape_css_identifier[w-1/2-w-1\\/2]` | 0.000 | **PASSED** |
| `test.test_make_tree::test_escape_css_identifier[a.b-a\\.b]` | 0.000 | **PASSED** |
| `test.test_make_tree::test_escape_css_identifier[a b-a\\ b]` | 0.000 | **PASSED** |
| `test.test_make_tree::test_escape_css_identifier[1abc-\\31 abc]` | 0.000 | **PASSED** |
| `test.test_make_tree::test_escape_css_identifier[-1abc--\\31 abc]` | 0.000 | **PASSED** |
| `test.test_make_tree::test_escape_css_identifier[--\\-]` | 0.000 | **PASSED** |
| `test.test_make_tree::test_escape_css_identifier[\u65e5\u672c\u8a9e-\u65e5\u672c\u8a9e]` | 0.000 | **PASSED** |
| `test.test_make_tree::test_make_css_selector_escapes_id_starting_with_digit` | 0.000 | **PASSED** |
| `test.test_make_tree::test_make_css_selector_escapes_tailwind_classes` | 0.000 | **PASSED** |
| `test.test_perf_reporting::test_parse_junit_xml_counts_statuses` | 0.005 | **PASSED** |
| `test.test_perf_reporting::test_format_bench_table_applies_layer_warn_thresholds_and_handles_skip` | 0.000 | **PASSED** |
| `test.test_perf_reporting::test_generate_report_preserves_existing_baseline_entries_and_passes_validate_docs` | 0.006 | **PASSED** |
| `test.test_perf_reporting::test_bench_python_requires_chromium_when_e2e_always` | 13.820 | **PASSED** |
| `test.test_perf_reporting::test_bench_python_runs_core_scorer_and_skips_e2e_when_requested` | 13.808 | **PASSED** |
| `test.test_perf_reporting::test_bench_python_e2e_harness_full_and_quick_scan_end_to_end` | 1.119 | **PASSED** |
| `test.test_playwright_helpers::test_setup_page_normal_operation` | 0.006 | **PASSED** |
| `test.test_playwright_helpers::test_setup_page_goto_timeout` | 0.005 | **PASSED** |
| `test.test_playwright_helpers::test_setup_page_wait_for_load_state_timeout_warns_but_returns_page` | 0.005 | **PASSED** |
| `test.test_playwright_helpers::test_setup_page_other_exception` | 0.004 | **PASSED** |
| `test.test_playwright_helpers::test_setup_page_reraises_unexpected_exception` | 0.004 | **PASSED** |
| `test.test_playwright_helpers::test_setup_page_closes_context_when_new_page_fails` | 0.004 | **PASSED** |
| `test.test_playwright_helpers::test_setup_page_closes_context_even_when_page_close_fails` | 0.005 | **PASSED** |
| `test.test_playwright_helpers::test_cleanup_setup_resources_closes_both_page_and_context` | 0.004 | **PASSED** |
| `test.test_playwright_helpers::test_cleanup_setup_resources_closes_context_when_page_is_none` | 0.004 | **PASSED** |
| `test.test_playwright_helpers::test_cleanup_setup_resources_closes_context_when_page_close_fails` | 0.004 | **PASSED** |
| `test.test_playwright_helpers::test_cleanup_setup_resources_logs_warning_when_both_closes_fail` | 0.004 | **PASSED** |
| `test.test_playwright_helpers::test_close_page_closes_page_and_context` | 0.004 | **PASSED** |
| `test.test_playwright_helpers::test_close_page_does_not_raise_when_close_fails` | 0.004 | **PASSED** |
| `test.test_playwright_helpers::test_close_page_does_not_raise_when_context_close_fails` | 0.004 | **PASSED** |
| `test.test_playwright_helpers::test_ensure_unique_selector_keeps_selector_when_unique` | 0.003 | **PASSED** |
| `test.test_playwright_helpers::test_ensure_unique_selector_replaces_with_path_when_duplicated` | 0.005 | **PASSED** |
| `test.test_playwright_helpers::test_ensure_unique_selector_keeps_selector_when_position_not_matched` | 0.003 | **PASSED** |
| `test.test_playwright_helpers::test_ensure_unique_selector_keeps_selector_when_evaluate_fails` | 0.003 | **PASSED** |
| `test.test_playwright_helpers::test_ensure_unique_selector_ignores_unexpected_result` | 0.003 | **PASSED** |
| `test.test_playwright_helpers::test_ensure_unique_selector_empty_selector` | 0.003 | **PASSED** |
| `test.test_playwright_helpers::test_ensure_unique_selector_uses_viewport_coordinates` | 0.003 | **PASSED** |
| `test.test_playwright_helpers::test_adjust_page_view_correctly_sets_viewport_and_scrolls` | 0.004 | **PASSED** |
| `test.test_playwright_helpers::test_fetch_robots_txt_success` | 0.003 | **PASSED** |
| `test.test_playwright_helpers::test_fetch_robots_txt_not_found` | 0.004 | **PASSED** |
| `test.test_playwright_helpers::test_fetch_robots_txt_network_error` | 0.003 | **PASSED** |
| `test.test_playwright_helpers::test_fetch_robots_txt_timeout_error` | 0.003 | **PASSED** |
| `test.test_playwright_helpers::test_fetch_robots_txt_sets_client_timeout` | 0.003 | **PASSED** |
| `test.test_playwright_helpers::test_is_scraping_allowed_allowed_path` | 0.001 | **PASSED** |
| `test.test_playwright_helpers::test_is_scraping_allowed_disallowed_path` | 0.001 | **PASSED** |
| `test.test_playwright_helpers::test_is_scraping_allowed_empty_robots_txt` | 0.001 | **PASSED** |
| `test.test_playwright_helpers::test_is_scraping_allowed_comment_and_empty_lines` | 0.001 | **PASSED** |
| `test.test_playwright_helpers::test_is_url_allowed_disallowed_path` | 0.002 | **PASSED** |
| `test.test_playwright_helpers::test_is_url_allowed_fetches_robots_once_per_origin` | 0.002 | **PASSED** |
| `test.test_playwright_helpers::test_is_url_allowed_caches_fetch_failure` | 0.002 | **PASSED** |
| `test.test_playwright_helpers::test_is_url_allowed_invalid_url_is_allowed` | 0.003 | **PASSED** |
| `test.test_playwright_helpers::test_is_url_allowed_deduplicates_concurrent_requests_same_origin` | 0.002 | **PASSED** |
| `test.test_playwright_helpers::test_is_url_allowed_works_across_multiple_event_loops` | 0.002 | **PASSED** |
| `test.test_playwright_helpers::test_save_screenshot_skips_disallowed_url` | 0.003 | **PASSED** |
| `test.test_playwright_helpers::test_generate_filename_basic_url` | 0.001 | **PASSED** |
| `test.test_playwright_helpers::test_generate_filename_url_with_query_params` | 0.001 | **PASSED** |
| `test.test_playwright_helpers::test_generate_filename_url_with_special_characters` | 0.001 | **PASSED** |
| `test.test_playwright_helpers::test_generate_filename_root_url` | 0.001 | **PASSED** |
| `test.test_playwright_helpers::test_generate_filename_url_with_trailing_slash` | 0.001 | **PASSED** |
| `test.test_playwright_helpers::test_generate_filename_sanitizes_port_and_invalid_filename_chars` | 0.001 | **PASSED** |
| `test.test_playwright_helpers::test_save_screenshot_success` | 0.006 | **PASSED** |
| `test.test_playwright_helpers::test_save_screenshot_invalid_url` | 0.003 | **PASSED** |
| `test.test_playwright_helpers::test_save_screenshot_retry_on_timeout` | 0.007 | **PASSED** |
| `test.test_playwright_helpers::test_save_screenshot_max_retries_exceeded` | 0.005 | **PASSED** |
| `test.test_playwright_helpers::test_save_screenshot_aspect_ratio` | 0.006 | **PASSED** |
| `test.test_playwright_helpers::test_save_screenshot_makedirs_called` | 0.007 | **PASSED** |
| `test.test_playwright_helpers::test_save_screenshot_playwright_error_retries_and_returns_none` | 0.006 | **PASSED** |
| `test.test_playwright_helpers::test_save_screenshot_reraises_unexpected_exception` | 0.005 | **PASSED** |
| `test.test_profile_config_store::test_schema_sections_and_defaults` | 0.000 | **PASSED** |
| `test.test_profile_config_store::test_schema_defaults_match_the_data_structure_specification` | 0.001 | **PASSED** |
| `test.test_profile_config_store::test_schema_ranges_and_choices_match_the_web_config_schema` | 0.001 | **PASSED** |
| `test.test_profile_config_store::test_section_validation_rejects_bad_values[scan-value0->= 1]` | 0.001 | **PASSED** |
| `test.test_profile_config_store::test_section_validation_rejects_bad_values[scan-value1-<= 16]` | 0.000 | **PASSED** |
| `test.test_profile_config_store::test_section_validation_rejects_bad_values[scan-value2-integer]` | 0.000 | **PASSED** |
| `test.test_profile_config_store::test_section_validation_rejects_bad_values[scan-value3-number]` | 0.000 | **PASSED** |
| `test.test_profile_config_store::test_section_validation_rejects_bad_values[scan-value4-number]` | 0.000 | **PASSED** |
| `test.test_profile_config_store::test_section_validation_rejects_bad_values[scan-value5-finite]` | 0.000 | **PASSED** |
| `test.test_profile_config_store::test_section_validation_rejects_bad_values[notification-value6-one of]` | 0.001 | **PASSED** |
| `test.test_profile_config_store::test_section_validation_rejects_bad_values[notification-value7-boolean]` | 0.000 | **PASSED** |
| `test.test_profile_config_store::test_section_validation_rejects_bad_values[screenshot-value8->= 100]` | 0.000 | **PASSED** |
| `test.test_profile_config_store::test_section_validation_rejects_bad_values[screenshot-value9-not an allowed item]` | 0.000 | **PASSED** |
| `test.test_profile_config_store::test_section_validation_rejects_bad_values[gmail-value10-not an allowed section]` | 0.000 | **PASSED** |
| `test.test_profile_config_store::test_section_validation_rejects_bad_values[scan-value11-object]` | 0.000 | **PASSED** |
| `test.test_profile_config_store::test_section_validation_accepts_partial_sections_and_floats` | 0.000 | **PASSED** |
| `test.test_profile_config_store::test_profile_name_validation_accepts[jav]` | 0.000 | **PASSED** |
| `test.test_profile_config_store::test_profile_name_validation_accepts[a_b-1]` | 0.000 | **PASSED** |
| `test.test_profile_config_store::test_profile_name_validation_accepts[AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA]` | 0.000 | **PASSED** |
| `test.test_profile_config_store::test_profile_name_validation_rejects[]` | 0.006 | **PASSED** |
| `test.test_profile_config_store::test_profile_name_validation_rejects[sample]` | 0.005 | **PASSED** |
| `test.test_profile_config_store::test_profile_name_validation_rejects[a/b]` | 0.005 | **PASSED** |
| `test.test_profile_config_store::test_profile_name_validation_rejects[..]` | 0.005 | **PASSED** |
| `test.test_profile_config_store::test_profile_name_validation_rejects[jav\n]` | 0.005 | **PASSED** |
| `test.test_profile_config_store::test_profile_name_validation_rejects[aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa]` | 0.005 | **PASSED** |
| `test.test_profile_config_store::test_profile_name_validation_rejects[None]` | 0.005 | **PASSED** |
| `test.test_profile_config_store::test_profile_name_validation_rejects[1]` | 0.005 | **PASSED** |
| `test.test_profile_config_store::test_resolution_without_rows_uses_common_then_default` | 0.007 | **PASSED** |
| `test.test_profile_config_store::test_resolution_without_any_config_is_default` | 0.006 | **PASSED** |
| `test.test_profile_config_store::test_resolution_prefers_profile_rows_section_by_section` | 0.009 | **PASSED** |
| `test.test_profile_config_store::test_common_config_is_read_every_time` | 0.007 | **PASSED** |
| `test.test_profile_config_store::test_unreadable_common_config_is_treated_as_empty_with_a_warning[scan: [\n]` | 0.006 | **PASSED** |
| `test.test_profile_config_store::test_unreadable_common_config_is_treated_as_empty_with_a_warning[- a\n]` | 0.007 | **PASSED** |
| `test.test_profile_config_store::test_unreadable_common_config_is_treated_as_empty_with_a_warning[scan: 1\n]` | 0.089 | **PASSED** |
| `test.test_profile_config_store::test_save_checks_revisions_and_assigns_new_ones` | 0.012 | **PASSED** |
| `test.test_profile_config_store::test_save_is_atomic_across_sections` | 0.009 | **PASSED** |
| `test.test_profile_config_store::test_save_null_returns_to_common_keeps_the_row_and_raises_revision` | 0.012 | **PASSED** |
| `test.test_profile_config_store::test_revisions_come_from_one_sequence_and_are_never_reused` | 0.066 | **PASSED** |
| `test.test_profile_config_store::test_save_rejects_bad_requests` | 0.006 | **PASSED** |
| `test.test_profile_config_store::test_concurrent_saves_with_the_same_revision_let_only_one_win` | 0.030 | **PASSED** |
| `test.test_profile_config_store::test_replace_changed_sections_writes_only_sections_that_differ` | 0.008 | **PASSED** |
| `test.test_profile_config_store::test_import_creates_missing_sections_with_defaults_and_renames` | 0.009 | **PASSED** |
| `test.test_profile_config_store::test_import_of_an_empty_file_creates_all_sections_with_defaults[]` | 0.008 | **PASSED** |
| `test.test_profile_config_store::test_import_of_an_empty_file_creates_all_sections_with_defaults[\n]` | 0.009 | **PASSED** |
| `test.test_profile_config_store::test_import_of_an_empty_file_creates_all_sections_with_defaults[null\n]` | 0.009 | **PASSED** |
| `test.test_profile_config_store::test_import_of_an_empty_file_creates_all_sections_with_defaults[# comment only\n]` | 0.009 | **PASSED** |
| `test.test_profile_config_store::test_import_keeps_sections_as_written_and_drops_unknown_parts_with_warnings` | 0.012 | **PASSED** |
| `test.test_profile_config_store::test_import_refuses_unreadable_files_without_recording_or_renaming[scan: [\n-YAML]` | 0.009 | **PASSED** |
| `test.test_profile_config_store::test_import_refuses_unreadable_files_without_recording_or_renaming[- a\n- b\n-\u6700\u4e0a\u4f4d]` | 0.013 | **PASSED** |
| `test.test_profile_config_store::test_import_refuses_unreadable_files_without_recording_or_renaming[scan: 1\n-\u7bc0 scan]` | 0.009 | **PASSED** |
| `test.test_profile_config_store::test_import_refuses_unreadable_files_without_recording_or_renaming[notification: [a]\n-\u7bc0 notification]` | 0.009 | **PASSED** |
| `test.test_profile_config_store::test_import_refuses_files_with_a_bad_encoding` | 0.006 | **PASSED** |
| `test.test_profile_config_store::test_read_config_file_matches_the_import_rules` | 0.001 | **PASSED** |
| `test.test_profile_config_store::test_import_without_a_file_records_nothing` | 0.008 | **PASSED** |
| `test.test_profile_config_store::test_import_happens_once_and_warns_about_a_leftover_file` | 0.010 | **PASSED** |
| `test.test_profile_config_store::test_import_keeps_rows_saved_before_the_file_appeared` | 0.011 | **PASSED** |
| `test.test_profile_config_store::test_import_still_counts_when_renaming_fails` | 0.008 | **PASSED** |
| `test.test_profile_config_store::test_import_keeps_numbered_imported_files` | 0.007 | **PASSED** |
| `test.test_profile_config_store::test_import_records_once_for_concurrent_callers` | 0.015 | **PASSED** |
| `test.test_quality_evaluator::test_is_no_results_page_with_keyword` | 0.002 | **PASSED** |
| `test.test_quality_evaluator::test_is_no_results_page_with_selector` | 0.001 | **PASSED** |
| `test.test_quality_evaluator::test_is_no_results_page_with_expected_selector` | 0.003 | **PASSED** |
| `test.test_quality_evaluator::test_is_no_results_page_with_neither` | 0.001 | **PASSED** |
| `test.test_quality_evaluator::test_find_result_container_finds_best_container` | 0.001 | **PASSED** |
| `test.test_quality_evaluator::test_find_result_container_no_clear_container` | 0.000 | **PASSED** |
| `test.test_quality_evaluator::test_quantify_search_results_with_valid_items` | 0.000 | **PASSED** |
| `test.test_quality_evaluator::test_quantify_search_results_no_container` | 0.000 | **PASSED** |
| `test.test_quality_evaluator::test_quantify_search_results_no_valid_items` | 0.000 | **PASSED** |
| `test.test_relevance_scorer::test_score_relevance_empty_list` | 0.001 | **PASSED** |
| `test.test_relevance_scorer::test_score_relevance_calculation` | 0.002 | **PASSED** |
| `test.test_relevance_scorer::test_calculate_jaccard` | 0.001 | **PASSED** |
| `test.test_relevance_scorer::test_calculate_jaccard_no_common_words` | 0.001 | **PASSED** |
| `test.test_relevance_scorer::test_calculate_jaccard_empty_strings` | 0.001 | **PASSED** |
| `test.test_relevance_scorer::test_calculate_sqs_no_results` | 0.001 | **PASSED** |
| `test.test_relevance_scorer::test_calculate_sqs_valid_score` | 0.001 | **PASSED** |
| `test.test_relevance_scorer::test_calculate_sqs_low_quality_score` | 0.001 | **PASSED** |
| `test.test_relevance_scorer::test_calculate_sqs_invalid_score` | 0.001 | **PASSED** |
| `test.test_relevance_scorer::test_calculate_sqs_negative_score_becomes_zero` | 0.001 | **PASSED** |
| `test.test_relevance_scorer::test_init_raises_import_error_when_sentence_transformers_missing` | 0.001 | **PASSED** |
| `test.test_relevance_scorer::test_init_raises_import_error_when_sklearn_missing` | 0.000 | **PASSED** |
| `test.test_relevance_scorer::test_score_relevance_raises_import_error_when_cosine_similarity_missing` | 0.001 | **PASSED** |
| `test.test_relevance_scorer::test_score_relevance_raises_import_error_when_cos_sim_missing` | 0.001 | **PASSED** |
| `test.test_run_test_gui::test_build_command_full_mode` | 0.187 | **PASSED** |
| `test.test_run_test_gui::test_build_command_quick_mode_with_selector` | 0.000 | **PASSED** |
| `test.test_run_test_gui::test_build_command_quick_mode_without_selector[case0]` | 0.000 | **PASSED** |
| `test.test_run_test_gui::test_build_command_quick_mode_without_selector[case1]` | 0.000 | **PASSED** |
| `test.test_run_test_gui::test_execute_subprocess_uses_module_cli_and_project_root_cwd` | 0.001 | **PASSED** |
| `test.test_run_test_gui::test_content_extractor_core_module_help_exits_zero` | 0.961 | **PASSED** |
| `test.test_scan_job_ownership::test_try_create_running_job_records_heartbeat_and_trigger_source` | 0.009 | **PASSED** |
| `test.test_scan_job_ownership::test_try_create_running_job_takes_over_a_stale_job` | 0.010 | **PASSED** |
| `test.test_scan_job_ownership::test_try_create_running_job_rejects_a_job_that_is_not_stale` | 0.008 | **PASSED** |
| `test.test_scan_job_ownership::test_try_create_running_job_uses_the_latest_heartbeat_not_started_at` | 0.009 | **PASSED** |
| `test.test_scan_job_ownership::test_try_create_running_job_only_takes_over_the_same_profile` | 0.009 | **PASSED** |
| `test.test_scan_job_ownership::test_stale_threshold_can_be_replaced_through_the_module_constant` | 0.009 | **PASSED** |
| `test.test_scan_job_ownership::test_started_job_without_heartbeat_uses_started_at` | 0.009 | **PASSED** |
| `test.test_scan_job_ownership::test_partial_unique_index_rejects_a_second_active_job_without_the_stale_logic` | 0.011 | **PASSED** |
| `test.test_scan_job_ownership::test_adopt_job_updates_heartbeat_of_a_running_job` | 0.009 | **PASSED** |
| `test.test_scan_job_ownership::test_adopt_job_rejects_another_profile` | 0.008 | **PASSED** |
| `test.test_scan_job_ownership::test_adopt_job_rejects_a_missing_job` | 0.006 | **PASSED** |
| `test.test_scan_job_ownership::test_adopt_job_rejects_a_finished_job_and_does_not_touch_it` | 0.010 | **PASSED** |
| `test.test_scan_job_ownership::test_touch_job_returns_true_while_running_and_false_after_finish` | 0.011 | **PASSED** |
| `test.test_scan_job_ownership::test_touch_job_returns_false_for_a_missing_job` | 0.006 | **PASSED** |
| `test.test_scan_job_ownership::test_fail_stale_jobs_fails_only_old_jobs_across_profiles` | 0.018 | **PASSED** |
| `test.test_scan_job_ownership::test_fail_stale_jobs_uses_the_default_ttl_constant` | 0.009 | **PASSED** |
| `test.test_scan_job_ownership::test_fail_stale_jobs_skips_a_job_updated_just_before` | 0.010 | **PASSED** |
| `test.test_scan_job_ownership::test_fail_stale_jobs_does_not_touch_a_job_finished_in_between` | 0.010 | **PASSED** |
| `test.test_scan_job_ownership::test_finish_job_does_not_overwrite_a_finished_job` | 0.010 | **PASSED** |
| `test.test_scan_job_ownership::test_finish_job_if_running_tells_whether_it_updated` | 0.010 | **PASSED** |
| `test.test_scan_job_ownership::test_finish_job_if_running_does_not_overwrite_a_stale_failed_job` | 0.014 | **PASSED** |
| `test.test_scan_job_ownership::test_finish_job_returns_none_for_a_missing_job_and_rejects_bad_status` | 0.008 | **PASSED** |
| `test.test_scan_job_ownership::test_cancel_job_succeeds_once_then_reports_already_finished` | 0.011 | **PASSED** |
| `test.test_scan_job_ownership::test_cancelled_job_is_finished_and_is_never_overwritten_by_stale_handling` | 0.010 | **PASSED** |
| `test.test_scan_job_ownership::test_cancel_job_for_a_succeeded_or_missing_job_returns_false` | 0.010 | **PASSED** |
| `test.test_scan_job_ownership::test_update_scan_results_writes_while_the_job_is_running` | 0.008 | **PASSED** |
| `test.test_scan_job_ownership::test_update_scan_results_writes_nothing_and_raises_when_the_job_is_not_running` | 0.014 | **PASSED** |
| `test.test_scan_job_ownership::test_update_scan_results_raises_for_a_missing_job` | 0.007 | **PASSED** |
| `test.test_scan_job_ownership::test_update_scan_results_raises_even_with_empty_updates_when_the_job_is_lost` | 0.010 | **PASSED** |
| `test.test_scan_job_ownership::test_update_scan_results_without_job_id_behaves_as_before` | 0.008 | **PASSED** |
| `test.test_scorer::test_calculate_depth_weight_at_base` | 0.000 | **PASSED** |
| `test.test_scorer::test_calculate_depth_weight_at_max` | 0.000 | **PASSED** |
| `test.test_scorer::test_calculate_depth_weight_at_mid` | 0.000 | **PASSED** |
| `test.test_scorer::test_calculate_depth_weight_exceeding_max` | 0.000 | **PASSED** |
| `test.test_scorer::test_calculate_depth_weight_negative_depth` | 0.000 | **PASSED** |
| `test.test_scorer::test_is_main_element_with_main_tag` | 0.000 | **PASSED** |
| `test.test_scorer::test_is_main_element_with_main_id` | 0.000 | **PASSED** |
| `test.test_scorer::test_is_main_element_with_main_id_case_insensitive` | 0.000 | **PASSED** |
| `test.test_scorer::test_is_main_element_with_irrelevant_tag_and_id` | 0.000 | **PASSED** |
| `test.test_scorer::test_is_main_element_with_no_attributes` | 0.000 | **PASSED** |
| `test.test_scorer::test_is_main_element_with_empty_attributes` | 0.000 | **PASSED** |
| `test.test_scorer::test_is_main_element_with_mixed_case_main_id` | 0.000 | **PASSED** |
| `test.test_scorer::test_is_main_element_with_main_in_class` | 0.000 | **PASSED** |
| `test.test_scorer::test_is_main_element_edge_cases[None-False]` | 0.000 | **PASSED** |
| `test.test_scorer::test_is_main_element_edge_cases[node_input1-False]` | 0.000 | **PASSED** |
| `test.test_scorer::test_is_main_element_edge_cases[node_input2-False]` | 0.000 | **PASSED** |
| `test.test_scorer::test_is_main_element_edge_cases[node_input3-False]` | 0.000 | **PASSED** |
| `test.test_scorer::test_is_valid_element_with_valid_container` | 0.000 | **PASSED** |
| `test.test_scorer::test_is_valid_element_with_invalid_tag` | 0.000 | **PASSED** |
| `test.test_scorer::test_is_valid_element_with_too_small_area` | 0.000 | **PASSED** |
| `test.test_scorer::test_is_valid_element_min_area_boundary[9-9-False]` | 0.000 | **PASSED** |
| `test.test_scorer::test_is_valid_element_min_area_boundary[10-9.9-False]` | 0.000 | **PASSED** |
| `test.test_scorer::test_is_valid_element_min_area_boundary[10-10-True]` | 0.003 | **PASSED** |
| `test.test_scorer::test_is_valid_element_min_area_boundary[100-1-True]` | 0.000 | **PASSED** |
| `test.test_scorer::test_is_valid_element_edge_cases[None-AttributeError-None]` | 0.000 | **PASSED** |
| `test.test_scorer::test_is_valid_element_edge_cases[node_input1-None-False]` | 0.000 | **PASSED** |
| `test.test_scorer::test_is_valid_element_edge_cases[node_input2-None-False]` | 0.000 | **PASSED** |
| `test.test_scorer::test_screen_occupancy_multiplier_at_peak` | 0.000 | **PASSED** |
| `test.test_scorer::test_screen_occupancy_multiplier_away_from_peak` | 0.000 | **PASSED** |
| `test.test_scorer::test_screen_occupancy_multiplier_at_zero` | 0.000 | **PASSED** |
| `test.test_scorer::test_screen_occupancy_multiplier_edge_cases[-0.1-0]` | 0.000 | **PASSED** |
| `test.test_scorer::test_screen_occupancy_multiplier_edge_cases[1.1-0]` | 0.000 | **PASSED** |
| `test.test_scorer::test_screen_occupancy_multiplier_edge_cases[None-0]` | 0.000 | **PASSED** |
| `test.test_scorer::test_score_link_length_zero` | 0.000 | **PASSED** |
| `test.test_scorer::test_score_link_length_at_mean` | 0.000 | **PASSED** |
| `test.test_scorer::test_score_link_length_very_high` | 0.000 | **PASSED** |
| `test.test_scorer::test_score_link_length_none_links` | 0.000 | **PASSED** |
| `test.test_scorer::test_score_link_length_non_list_links` | 0.000 | **PASSED** |
| `test.test_scorer::test_score_text_length_zero` | 0.000 | **PASSED** |
| `test.test_scorer::test_score_text_length_at_mean` | 0.000 | **PASSED** |
| `test.test_scorer::test_score_text_length_very_high` | 0.000 | **PASSED** |
| `test.test_scorer::test_score_text_length_none_text` | 0.000 | **PASSED** |
| `test.test_scorer::test_score_text_length_non_string_text` | 0.000 | **PASSED** |
| `test.test_scorer::test_find_candidates` | 0.002 | **PASSED** |
| `test.test_scorer::test_score_parent_and_children_depth_weighting` | 0.001 | **PASSED** |
| `test.test_scorer::test_rescore_relative_coordinates_preserve_ranking_across_parent_positions` | 0.002 | **PASSED** |
| `test.test_scorer::test_score_parent_and_children_deduplicates_with_seen` | 0.002 | **PASSED** |
| `test.test_search_and_validate::test_search_on_google_returns_unique_urls_in_order_and_skips_empty` | 0.005 | **PASSED** |
| `test.test_search_and_validate::test_search_on_google_returns_empty_and_closes_page_on_playwright_error` | 0.004 | **PASSED** |
| `test.test_search_and_validate::test_main_stops_when_no_search_results` | 0.002 | **PASSED** |
| `test.test_search_and_validate::test_main_evaluates_only_top_five_urls` | 0.003 | **PASSED** |
| `test.test_search_and_validate::test_main_selects_only_valid_pages_containing_keyword` | 0.003 | **PASSED** |
| `test.test_search_and_validate::test_main_continues_after_a_url_fails` | 0.003 | **PASSED** |
| `test.test_search_quality_config::test_load_json_config_success` | 0.002 | **PASSED** |
| `test.test_search_quality_config::test_load_json_config_file_not_found` | 0.002 | **PASSED** |
| `test.test_search_quality_config::test_load_json_config_invalid_json` | 0.003 | **PASSED** |
| `test.test_search_quality_evaluate::test_returns_none_when_extraction_fails` | 0.083 | **PASSED** |
| `test.test_search_quality_evaluate::test_returns_extracted_node_when_page_setup_fails` | 0.002 | **PASSED** |
| `test.test_search_quality_evaluate::test_no_results_page_is_marked_empty_and_page_is_closed` | 0.002 | **PASSED** |
| `test.test_search_quality_evaluate::test_zero_valid_items_is_treated_as_empty` | 0.002 | **PASSED** |
| `test.test_search_quality_evaluate::test_full_flow_sets_relevance_statistics_and_sqs` | 0.003 | **PASSED** |
| `test.test_search_quality_evaluate::test_empty_scored_items_leaves_sqs_unset` | 0.003 | **PASSED** |
| `test.test_search_quality_evaluate::test_page_is_closed_even_when_scoring_raises` | 0.003 | **PASSED** |
| `test.test_search_quality_evaluate::test_standalone_launches_evaluates_and_closes_browser` | 0.003 | **PASSED** |
| `test.test_search_quality_evaluate::test_standalone_closes_browser_when_evaluation_raises` | 0.002 | **PASSED** |
| `test.test_sqlite_store::test_import_url_file_once_imports_valid_records_and_renames_the_file` | 0.009 | **PASSED** |
| `test.test_sqlite_store::test_import_url_file_once_without_a_file_is_not_recorded` | 0.008 | **PASSED** |
| `test.test_sqlite_store::test_import_url_file_once_treats_an_empty_file_as_zero_urls` | 0.007 | **PASSED** |
| `test.test_sqlite_store::test_import_url_file_once_refuses_unreadable_file_and_changes_nothing[{not json-JSON \u3068\u3057\u3066\u4e0d\u6b63]` | 0.008 | **PASSED** |
| `test.test_sqlite_store::test_import_url_file_once_refuses_unreadable_file_and_changes_nothing[{"url": "https://example.com"}-\u914d\u5217\u3067\u306f\u306a\u3044]` | 0.008 | **PASSED** |
| `test.test_sqlite_store::test_import_url_file_once_refuses_unreadable_file_and_changes_nothing[\xff\xfe\x00-\u8aad\u307f\u8fbc\u307f\u306b\u5931\u6557]` | 0.008 | **PASSED** |
| `test.test_sqlite_store::test_import_url_file_once_merges_with_rows_already_in_the_database` | 0.015 | **PASSED** |
| `test.test_sqlite_store::test_import_url_file_once_keeps_numbered_imported_files` | 0.008 | **PASSED** |
| `test.test_sqlite_store::test_import_url_file_once_records_once_for_concurrent_callers` | 0.012 | **PASSED** |
| `test.test_sqlite_store::test_add_and_delete_urls` | 0.008 | **PASSED** |
| `test.test_sqlite_store::test_update_scan_results_writes_only_scan_fields_per_row` | 0.008 | **PASSED** |
| `test.test_sqlite_store::test_update_scan_results_keeps_urls_added_and_does_not_revive_deleted_urls` | 0.009 | **PASSED** |
| `test.test_sqlite_store::test_update_scan_results_applies_url_change_and_skips_it_on_conflict` | 0.012 | **PASSED** |
| `test.test_sqlite_store::test_try_create_running_job_enforces_single_active_job_per_profile` | 0.013 | **PASSED** |
| `test.test_storage_migration::test_migrations_are_contiguous_and_marks_never_exceed_version` | 0.000 | **PASSED** |
| `test.test_storage_migration::test_new_database_is_created_at_latest_version` | 0.013 | **PASSED** |
| `test.test_storage_migration::test_empty_file_is_treated_as_new_database` | 0.006 | **PASSED** |
| `test.test_storage_migration::test_concurrent_open_of_new_database_creates_schema_once` | 0.024 | **PASSED** |
| `test.test_storage_migration::test_ensure_database_survives_concurrent_creation_commit_during_inspect` | 0.006 | **PASSED** |
| `test.test_storage_migration::test_legacy_database_is_not_opened_and_is_left_untouched` | 0.015 | **PASSED** |
| `test.test_storage_migration::test_migrate_legacy_database_takes_backup_and_keeps_data` | 0.020 | **PASSED** |
| `test.test_storage_migration::test_second_backup_in_same_second_does_not_overwrite` | 0.019 | **PASSED** |
| `test.test_storage_migration::test_dry_run_reports_plan_and_changes_nothing` | 0.014 | **PASSED** |
| `test.test_storage_migration::test_up_to_date_database_needs_no_migration_and_no_backup` | 0.006 | **PASSED** |
| `test.test_storage_migration::test_migrate_creates_latest_schema_for_empty_database_without_backup` | 0.005 | **PASSED** |
| `test.test_storage_migration::test_migrate_missing_database_is_an_error` | 0.001 | **PASSED** |
| `test.test_storage_migration::test_unfinished_jobs_block_migration_until_confirmed` | 0.021 | **PASSED** |
| `test.test_storage_migration::test_dry_run_reports_blocking_jobs_without_raising` | 0.014 | **PASSED** |
| `test.test_storage_migration::test_newer_database_with_compatible_mark_opens` | 0.008 | **PASSED** |
| `test.test_storage_migration::test_newer_database_with_incompatible_mark_is_refused` | 0.009 | **PASSED** |
| `test.test_storage_migration::test_versioned_database_without_schema_meta_is_refused` | 0.008 | **PASSED** |
| `test.test_storage_migration::test_unknown_tables_and_columns_do_not_break_current_code` | 0.012 | **PASSED** |
| `test.test_storage_migration::test_version_3_adds_config_tables_and_raises_the_mark_to_3` | 0.000 | **PASSED** |
| `test.test_storage_migration::test_version_4_adds_heartbeat_and_the_active_job_index_without_raising_the_mark` | 0.000 | **PASSED** |
| `test.test_storage_migration::test_new_database_has_heartbeat_column_and_active_job_index_and_no_relay_tables` | 0.007 | **PASSED** |
| `test.test_storage_migration::test_version_3_database_is_migrated_to_latest_keeping_data` | 0.012 | **PASSED** |
| `test.test_storage_migration::test_version_3_with_one_unfinished_job_per_profile_migrates_without_confirmation` | 0.010 | **PASSED** |
| `test.test_storage_migration::test_version_3_with_duplicate_unfinished_jobs_blocks_until_confirmed` | 0.016 | **PASSED** |
| `test.test_storage_migration::test_dry_run_with_duplicate_unfinished_jobs_reports_without_raising_or_changing` | 0.008 | **PASSED** |
| `test.test_storage_migration::test_cli_dry_run_and_run_show_duplicate_unfinished_jobs` | 0.020 | **PASSED** |
| `test.test_storage_migration::test_cli_shows_version_4_and_5_changes_for_a_version_3_database` | 0.013 | **PASSED** |
| `test.test_storage_migration::test_version_3_code_still_works_on_a_version_4_database` | 0.008 | **PASSED** |
| `test.test_storage_migration::test_version_2_database_is_migrated_to_the_latest_version_keeping_data` | 0.012 | **PASSED** |
| `test.test_storage_migration::test_version_2_code_refuses_the_migrated_database` | 0.006 | **PASSED** |
| `test.test_storage_migration::test_compatibility_mark_rises_only_for_incompatible_changes_and_never_falls` | 0.024 | **PASSED** |
| `test.test_storage_migration::test_compatible_step_keeps_mark_and_older_code_still_opens` | 0.010 | **PASSED** |
| `test.test_storage_migration::test_cli_dry_run_run_and_error_codes` | 0.023 | **PASSED** |
| `test.test_storage_migration::test_cli_previews_and_imports_legacy_url_files_once_per_profile` | 0.029 | **PASSED** |
| `test.test_storage_migration::test_cli_reports_unreadable_legacy_url_file_with_its_own_exit_code` | 0.008 | **PASSED** |
| `test.test_storage_migration::test_cli_previews_and_imports_profile_config_files_once` | 0.029 | **PASSED** |
| `test.test_storage_migration::test_cli_reports_unreadable_profile_config_with_exit_code_81` | 0.012 | **PASSED** |
| `test.test_storage_migration::test_server_main_stops_with_migration_exit_code_for_legacy_database` | 0.016 | **PASSED** |
| `test.test_storage_migration::test_version_5_drops_relay_tables_and_raises_the_mark_to_5` | 0.000 | **PASSED** |
| `test.test_storage_migration::test_version_4_with_empty_relay_tables_migrates_without_confirmation` | 0.013 | **PASSED** |
| `test.test_storage_migration::test_version_4_with_non_empty_relay_tables_blocks_until_confirmed` | 0.013 | **PASSED** |
| `test.test_storage_migration::test_version_4_code_refuses_version_5_database` | 0.006 | **PASSED** |
| `test.test_text_struct.TestIsSafeHttpUrl::test_accepts_valid_http_https_urls[http://example.com]` | 0.000 | **PASSED** |
| `test.test_text_struct.TestIsSafeHttpUrl::test_accepts_valid_http_https_urls[https://example.com/path?a=1&b=2#frag]` | 0.000 | **PASSED** |
| `test.test_text_struct.TestIsSafeHttpUrl::test_accepts_valid_http_https_urls[HTTPS://EXAMPLE.COM/Page]` | 0.000 | **PASSED** |
| `test.test_text_struct.TestIsSafeHttpUrl::test_accepts_valid_http_https_urls[  https://example.com/trimmed  ]` | 0.000 | **PASSED** |
| `test.test_text_struct.TestIsSafeHttpUrl::test_accepts_valid_http_https_urls[http://localhost:8080/status]` | 0.000 | **PASSED** |
| `test.test_text_struct.TestIsSafeHttpUrl::test_accepts_valid_http_https_urls[http://[::1]:8000/]` | 0.000 | **PASSED** |
| `test.test_text_struct.TestIsSafeHttpUrl::test_rejects_unsafe_or_invalid_urls[javascript:alert(1)]` | 0.000 | **PASSED** |
| `test.test_text_struct.TestIsSafeHttpUrl::test_rejects_unsafe_or_invalid_urls[JAVASCRIPT:alert(1)]` | 0.000 | **PASSED** |
| `test.test_text_struct.TestIsSafeHttpUrl::test_rejects_unsafe_or_invalid_urls[  javascript:alert(1)]` | 0.000 | **PASSED** |
| `test.test_text_struct.TestIsSafeHttpUrl::test_rejects_unsafe_or_invalid_urls[java\tscript:alert(1)]` | 0.000 | **PASSED** |
| `test.test_text_struct.TestIsSafeHttpUrl::test_rejects_unsafe_or_invalid_urls[java\nscript:alert(1)]` | 0.000 | **PASSED** |
| `test.test_text_struct.TestIsSafeHttpUrl::test_rejects_unsafe_or_invalid_urls[data:text/html,<script>alert(1)</script>]` | 0.000 | **PASSED** |
| `test.test_text_struct.TestIsSafeHttpUrl::test_rejects_unsafe_or_invalid_urls[vbscript:msgbox(1)]` | 0.000 | **PASSED** |
| `test.test_text_struct.TestIsSafeHttpUrl::test_rejects_unsafe_or_invalid_urls[file:///etc/passwd]` | 0.000 | **PASSED** |
| `test.test_text_struct.TestIsSafeHttpUrl::test_rejects_unsafe_or_invalid_urls[/relative/path]` | 0.000 | **PASSED** |
| `test.test_text_struct.TestIsSafeHttpUrl::test_rejects_unsafe_or_invalid_urls[relative/path]` | 0.000 | **PASSED** |
| `test.test_text_struct.TestIsSafeHttpUrl::test_rejects_unsafe_or_invalid_urls[//evil.example.com/path]` | 0.000 | **PASSED** |
| `test.test_text_struct.TestIsSafeHttpUrl::test_rejects_unsafe_or_invalid_urls[http:example.com]` | 0.000 | **PASSED** |
| `test.test_text_struct.TestIsSafeHttpUrl::test_rejects_unsafe_or_invalid_urls[https://]` | 0.000 | **PASSED** |
| `test.test_text_struct.TestIsSafeHttpUrl::test_rejects_unsafe_or_invalid_urls[http:///]` | 0.002 | **PASSED** |
| `test.test_text_struct.TestIsSafeHttpUrl::test_rejects_unsafe_or_invalid_urls[http://user@]` | 0.000 | **PASSED** |
| `test.test_text_struct.TestIsSafeHttpUrl::test_rejects_unsafe_or_invalid_urls[http://[invalid]` | 0.000 | **PASSED** |
| `test.test_text_struct.TestIsSafeHttpUrl::test_rejects_unsafe_or_invalid_urls[https://example.com/\x00evil]` | 0.000 | **PASSED** |
| `test.test_text_struct.TestIsSafeHttpUrl::test_rejects_unsafe_or_invalid_urls[]` | 0.000 | **PASSED** |
| `test.test_text_struct.TestIsSafeHttpUrl::test_rejects_unsafe_or_invalid_urls[   ]` | 0.000 | **PASSED** |
| `test.test_text_struct.TestIsSafeHttpUrl::test_rejects_unsafe_or_invalid_urls[None]` | 0.000 | **PASSED** |
| `test.test_text_struct.TestIsSafeHttpUrl::test_rejects_unsafe_or_invalid_urls[123]` | 0.000 | **PASSED** |
| `test.test_text_struct.TestGenerateHtml::test_valid_http_https_urls_render_anchor_href[http://example.com/news]` | 0.002 | **PASSED** |
| `test.test_text_struct.TestGenerateHtml::test_valid_http_https_urls_render_anchor_href[https://example.com/updates?page=1]` | 0.002 | **PASSED** |
| `test.test_text_struct.TestGenerateHtml::test_trimmed_valid_url_renders_clean_href` | 0.002 | **PASSED** |
| `test.test_text_struct.TestGenerateHtml::test_html_special_characters_are_autoescaped` | 0.002 | **PASSED** |
| `test.test_text_struct.TestGenerateHtml::test_unsafe_or_non_http_urls_do_not_render_href[javascript:alert(1)]` | 0.002 | **PASSED** |
| `test.test_text_struct.TestGenerateHtml::test_unsafe_or_non_http_urls_do_not_render_href[JAVASCRIPT:alert(1)]` | 0.002 | **PASSED** |
| `test.test_text_struct.TestGenerateHtml::test_unsafe_or_non_http_urls_do_not_render_href[java\tscript:alert(1)]` | 0.002 | **PASSED** |
| `test.test_text_struct.TestGenerateHtml::test_unsafe_or_non_http_urls_do_not_render_href[data:text/html,<script>alert(1)</script>]` | 0.002 | **PASSED** |
| `test.test_text_struct.TestGenerateHtml::test_unsafe_or_non_http_urls_do_not_render_href[vbscript:msgbox(1)]` | 0.002 | **PASSED** |
| `test.test_text_struct.TestGenerateHtml::test_unsafe_or_non_http_urls_do_not_render_href[file:///etc/passwd]` | 0.002 | **PASSED** |
| `test.test_text_struct.TestGenerateHtml::test_unsafe_or_non_http_urls_do_not_render_href[/relative/path]` | 0.002 | **PASSED** |
| `test.test_text_struct.TestGenerateHtml::test_unsafe_or_non_http_urls_do_not_render_href[relative/path.html]` | 0.002 | **PASSED** |
| `test.test_text_struct.TestGenerateHtml::test_unsafe_or_non_http_urls_do_not_render_href[//evil.example.com/phish]` | 0.002 | **PASSED** |
| `test.test_text_struct.TestGenerateHtml::test_unsafe_or_non_http_urls_do_not_render_href[http:example.com]` | 0.002 | **PASSED** |
| `test.test_text_struct.TestGenerateHtml::test_unsafe_or_non_http_urls_do_not_render_href[https://]` | 0.002 | **PASSED** |
| `test.test_text_struct.TestGenerateHtml::test_unsafe_url_with_html_special_chars_is_escaped_plain_text` | 0.002 | **PASSED** |
| `test.test_text_struct.TestGenerateHtml::test_mixed_safe_and_unsafe_urls_only_links_safe_urls` | 0.002 | **PASSED** |
| `test.test_util_str::test_get_domain[http://example.com/path-example.com]` | 0.000 | **PASSED** |
| `test.test_util_str::test_get_domain[https://www.google.com/search?q=pytest-www.google.com]` | 0.000 | **PASSED** |
| `test.test_util_str::test_get_domain[ftp://files.example.org-files.example.org]` | 0.000 | **PASSED** |
| `test.test_util_str::test_get_domain[http://localhost:8000-localhost:8000]` | 0.000 | **PASSED** |
| `test.test_util_str::test_sanitize_filename_part[example.com-example.com]` | 0.000 | **PASSED** |
| `test.test_util_str::test_sanitize_filename_part[localhost:8000-localhost_8000]` | 0.000 | **PASSED** |
| `test.test_util_str::test_sanitize_filename_part[127.0.0.1:8080-127.0.0.1_8080]` | 0.000 | **PASSED** |
| `test.test_util_str::test_sanitize_filename_part[a<b>c:d/e\\f|g?h*i"j-a_b_c_d_e_f_g_h_i_j]` | 0.000 | **PASSED** |
| `test.test_util_str::test_util_handle_path_creates_file_with_extension` | 0.003 | **PASSED** |
| `test.test_util_str::test_util_handle_path_creates_directory` | 0.001 | **PASSED** |
| `test.test_util_str::test_util_handle_path_creates_file_with_custom_name` | 0.002 | **PASSED** |
| `test.test_util_str::test_util_handle_path_file_already_exists` | 0.002 | **PASSED** |
| `test.test_util_str::test_util_handle_path_directory_already_exists` | 0.001 | **PASSED** |
| `test.test_util_str::test_util_handle_path_trailing_slash_with_dot_creates_directory` | 0.001 | **PASSED** |
| `test.test_util_str::test_ensure_file_without_parent_directory_and_no_exec_bit` | 0.001 | **PASSED** |
| `test.test_util_str::test_ensure_file_returns_none_and_logs_on_os_error` | 0.001 | **PASSED** |
| `test.test_util_str::test_ensure_dir_returns_none_and_logs_on_os_error` | 0.001 | **PASSED** |
| `test.test_web_api_auth::test_auth_config_is_fail_closed_when_unconfigured` | 0.000 | **PASSED** |
| `test.test_web_api_auth::test_static_token_verification` | 0.000 | **PASSED** |
| `test.test_web_api_auth::test_password_hash_verification_and_signed_token_lifecycle` | 0.001 | **PASSED** |
| `test.test_web_api_auth::test_hash_cli_outputs_valid_env_lines_and_hash_only` | 0.133 | **PASSED** |
| `test.test_web_api_auth::test_hash_cli_rejects_mismatch_and_empty_password` | 0.001 | **PASSED** |
| `test.test_web_api_auth::test_hash_cli_interactive_matching_passwords` | 0.033 | **PASSED** |
| `test.test_web_api_auth::test_auth_config_from_env_invalid_ttl_and_plaintext_password` | 0.000 | **PASSED** |
| `test.test_web_api_auth::test_verify_password_rejects_malformed_pbkdf2_hashes` | 0.000 | **PASSED** |
| `test.test_web_api_auth::test_verify_bearer_token_rejects_malformed_payloads_even_with_valid_signature` | 0.000 | **PASSED** |
| `test.test_web_api_job_ownership::test_runner_receives_the_profile_and_the_registered_job_id` | 0.022 | **PASSED** |
| `test.test_web_api_job_ownership::test_server_does_not_overwrite_a_job_finished_by_the_cli` | 0.219 | **PASSED** |
| `test.test_web_api_job_ownership::test_server_keeps_the_failure_reason_written_by_the_cli` | 0.222 | **PASSED** |
| `test.test_web_api_job_ownership::test_server_fails_a_job_the_cli_could_not_finish[0-Scan process exited without finishing the job.]` | 0.020 | **PASSED** |
| `test.test_web_api_job_ownership::test_server_fails_a_job_the_cli_could_not_finish[3-Scan process exited with code 3.]` | 0.018 | **PASSED** |
| `test.test_web_api_job_ownership::test_server_fails_the_job_when_the_runner_raises` | 0.040 | **PASSED** |
| `test.test_web_api_job_ownership::test_server_shutdown_fails_the_unfinished_job_conditionally` | 0.018 | **PASSED** |
| `test.test_web_api_job_ownership::test_server_shutdown_does_not_overwrite_a_job_that_is_already_finished` | 0.018 | **PASSED** |
| `test.test_web_api_job_ownership::test_startup_does_not_fail_unfinished_jobs` | 0.010 | **PASSED** |
| `test.test_web_api_job_ownership::test_list_and_get_fail_stale_jobs_before_returning` | 0.022 | **PASSED** |
| `test.test_web_api_job_ownership::test_stale_job_no_longer_blocks_a_new_scan` | 0.020 | **PASSED** |
| `test.test_web_api_job_ownership::test_cancel_api_fails_the_running_job_and_the_owner_is_not_overwritten` | 0.223 | **PASSED** |
| `test.test_web_api_job_ownership::test_cancel_api_returns_404_for_a_missing_job_and_409_for_a_finished_job` | 0.017 | **PASSED** |
| `test.test_web_api_job_ownership::test_cancel_api_requires_authentication` | 0.012 | **PASSED** |
| `test.test_web_api_job_ownership::test_cancel_api_follows_the_base_path` | 0.015 | **PASSED** |
| `test.test_web_api_job_ownership::test_default_runner_passes_the_job_id_in_the_environment_and_only_the_profile_as_argument` | 0.023 | **PASSED** |
| `test.test_web_api_job_ownership::test_default_runner_terminates_the_cli_when_cancelled` | 0.053 | **PASSED** |
| `test.test_web_api_job_ownership::test_stop_process_kills_a_process_that_ignores_terminate` | 0.051 | **PASSED** |
| `test.test_web_api_job_ownership::test_stop_process_does_not_kill_a_process_that_stops_after_terminate` | 0.001 | **PASSED** |
| `test.test_web_api_server::test_create_app_always_fails_closed_without_auth` | 0.002 | **PASSED** |
| `test.test_web_api_server::test_auth_login_and_bearer_protection` | 0.011 | **PASSED** |
| `test.test_web_api_server::test_login_rate_limiting_blocks_repeated_failures_and_resets_on_success` | 0.012 | **PASSED** |
| `test.test_web_api_server::test_profile_urls_config_images_and_logs_crud_and_security` | 0.031 | **PASSED** |
| `test.test_web_api_server::test_scan_trigger_prevents_concurrent_runs_and_keeps_urls_edited_during_scan` | 0.028 | **PASSED** |
| `test.test_web_api_server::test_startup_keeps_unfinished_jobs_and_start_scan_handles_task_start_failure` | 0.023 | **PASSED** |
| `test.test_web_api_server::test_scan_is_refused_while_legacy_url_file_is_unreadable` | 0.020 | **PASSED** |
| `test.test_web_api_server::test_get_config_imports_profile_file_once_and_reports_sections` | 0.021 | **PASSED** |
| `test.test_web_api_server::test_patch_config_saves_changed_sections_with_revisions` | 0.024 | **PASSED** |
| `test.test_web_api_server::test_patch_config_rejects_bad_requests_without_saving[payload0-invalid_payload]` | 0.012 | **PASSED** |
| `test.test_web_api_server::test_patch_config_rejects_bad_requests_without_saving[payload1-invalid_payload]` | 0.012 | **PASSED** |
| `test.test_web_api_server::test_patch_config_rejects_bad_requests_without_saving[payload2-invalid_payload]` | 0.012 | **PASSED** |
| `test.test_web_api_server::test_patch_config_rejects_bad_requests_without_saving[payload3-unsupported_config_section]` | 0.012 | **PASSED** |
| `test.test_web_api_server::test_patch_config_rejects_bad_requests_without_saving[payload4-invalid_section_payload]` | 0.012 | **PASSED** |
| `test.test_web_api_server::test_patch_config_rejects_bad_requests_without_saving[payload5-invalid_section_payload]` | 0.011 | **PASSED** |
| `test.test_web_api_server::test_patch_config_rejects_bad_requests_without_saving[payload6-invalid_revision]` | 0.012 | **PASSED** |
| `test.test_web_api_server::test_patch_config_rejects_bad_requests_without_saving[payload7-invalid_revision]` | 0.011 | **PASSED** |
| `test.test_web_api_server::test_patch_config_rejects_bad_requests_without_saving[payload8-invalid_section_type]` | 0.013 | **PASSED** |
| `test.test_web_api_server::test_patch_config_rejects_bad_requests_without_saving[payload9-invalid_config_value]` | 0.012 | **PASSED** |
| `test.test_web_api_server::test_patch_config_rejects_bad_requests_without_saving[payload10-invalid_config_value]` | 0.012 | **PASSED** |
| `test.test_web_api_server::test_patch_config_rejects_bad_requests_without_saving[payload11-invalid_config_value]` | 0.012 | **PASSED** |
| `test.test_web_api_server::test_put_config_is_kept_for_compatibility_and_writes_only_changed_sections` | 0.018 | **PASSED** |
| `test.test_web_api_server::test_unreadable_profile_config_refuses_scan_but_config_endpoints_still_work` | 0.034 | **PASSED** |
| `test.test_web_api_server::test_static_ui_serving_and_api_404_isolation` | 0.017 | **PASSED** |
| `test.test_web_api_server::test_relay_endpoints_and_token_query_param_are_removed` | 0.011 | **PASSED** |
| `test.test_web_api_server::test_subpath_base_path_mounts_ui_and_api_under_identifier` | 0.017 | **PASSED** |
| `test.test_web_api_server::test_normalize_base_path_accepts_valid_values[None-]` | 0.000 | **PASSED** |
| `test.test_web_api_server::test_normalize_base_path_accepts_valid_values[-]` | 0.000 | **PASSED** |
| `test.test_web_api_server::test_normalize_base_path_accepts_valid_values[   -]` | 0.000 | **PASSED** |
| `test.test_web_api_server::test_normalize_base_path_accepts_valid_values[/-]` | 0.000 | **PASSED** |
| `test.test_web_api_server::test_normalize_base_path_accepts_valid_values[web-checker-/web-checker]` | 0.000 | **PASSED** |
| `test.test_web_api_server::test_normalize_base_path_accepts_valid_values[/web-checker/-/web-checker]` | 0.000 | **PASSED** |
| `test.test_web_api_server::test_normalize_base_path_accepts_valid_values[  /ops/web_checker-2/  -/ops/web_checker-2]` | 0.000 | **PASSED** |
| `test.test_web_api_server::test_normalize_base_path_accepts_valid_values[aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa-/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa]` | 0.000 | **PASSED** |
| `test.test_web_api_server::test_normalize_base_path_rejects_invalid_values[/bad path]` | 0.000 | **PASSED** |
| `test.test_web_api_server::test_normalize_base_path_rejects_invalid_values[/..]` | 0.000 | **PASSED** |
| `test.test_web_api_server::test_normalize_base_path_rejects_invalid_values[/a/../b]` | 0.000 | **PASSED** |
| `test.test_web_api_server::test_normalize_base_path_rejects_invalid_values[/a//b]` | 0.000 | **PASSED** |
| `test.test_web_api_server::test_normalize_base_path_rejects_invalid_values[/a.b]` | 0.000 | **PASSED** |
| `test.test_web_api_server::test_normalize_base_path_rejects_invalid_values[/\u65e5\u672c\u8a9e]` | 0.000 | **PASSED** |
| `test.test_web_api_server::test_normalize_base_path_rejects_invalid_values[/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa]` | 0.000 | **PASSED** |
| `test.test_web_api_server::test_normalize_base_path_rejects_invalid_values[/a?b]` | 0.000 | **PASSED** |
| `test.test_web_api_server::test_normalize_base_path_rejects_invalid_values[/a%2Fb]` | 0.000 | **PASSED** |
| `test.test_web_api_server::test_base_path_env_fallback_and_explicit_override` | 0.011 | **PASSED** |
| `test.test_web_api_server::test_main_passes_base_path_option_to_app` | 0.008 | **PASSED** |
| `test.test_web_api_server::test_subpath_auth_fail_closed_and_prefix_isolation` | 0.014 | **PASSED** |
| `test.test_web_api_server::test_index_without_head_tag_is_served_unmodified` | 0.010 | **PASSED** |
| `test.test_web_cheacker::test_user_skips_mail_settings_when_email_notifications_are_disabled` | 0.010 | **PASSED** |
| `test.test_web_cheacker::test_user_requires_mail_settings_when_email_notifications_are_enabled` | 0.010 | **PASSED** |
| `test.test_web_cheacker::test_main_cleans_temp_dir_when_save_screenshot_raises` | 0.030 | **PASSED** |
| `test.test_web_cheacker::test_main_cleans_temp_dir_when_notification_raises` | 0.032 | **PASSED** |
| `test.test_web_cheacker::test_main_cleans_temp_dir_when_async_playwright_raises` | 0.029 | **PASSED** |
| `test.test_web_cheacker::test_data_manager_save_data_writes_changed_row_to_the_database` | 0.017 | **PASSED** |
| `test.test_web_cheacker::test_data_manager_save_data_preserves_database_on_write_failure` | 0.019 | **PASSED** |
| `test.test_web_cheacker::test_process_url_async_records_error_list_and_clears_data_on_failure` | 0.019 | **PASSED** |
| `test.test_web_cheacker_logic::test_safe_parse_datetime_returns_epoch_for_empty_or_non_string[]` | 0.000 | **PASSED** |
| `test.test_web_cheacker_logic::test_safe_parse_datetime_returns_epoch_for_empty_or_non_string[None]` | 0.000 | **PASSED** |
| `test.test_web_cheacker_logic::test_safe_parse_datetime_returns_epoch_for_empty_or_non_string[123]` | 0.000 | **PASSED** |
| `test.test_web_cheacker_logic::test_safe_parse_datetime_accepts_iso_and_legacy_formats_as_utc[2024-01-02T03:04:05Z-expected0]` | 0.000 | **PASSED** |
| `test.test_web_cheacker_logic::test_safe_parse_datetime_accepts_iso_and_legacy_formats_as_utc[2024-01-02T12:04:05+09:00-expected1]` | 0.000 | **PASSED** |
| `test.test_web_cheacker_logic::test_safe_parse_datetime_accepts_iso_and_legacy_formats_as_utc[2024-01-02 03:04:05-expected2]` | 0.000 | **PASSED** |
| `test.test_web_cheacker_logic::test_safe_parse_datetime_accepts_iso_and_legacy_formats_as_utc[20240102 03:04:05-expected3]` | 0.000 | **PASSED** |
| `test.test_web_cheacker_logic::test_safe_parse_datetime_accepts_iso_and_legacy_formats_as_utc[2024/01/02 03:04-expected4]` | 0.001 | **PASSED** |
| `test.test_web_cheacker_logic::test_safe_parse_datetime_accepts_iso_and_legacy_formats_as_utc[2024/01/02-expected5]` | 0.001 | **PASSED** |
| `test.test_web_cheacker_logic::test_safe_parse_datetime_falls_back_to_epoch_for_unparseable_text` | 0.000 | **PASSED** |
| `test.test_web_cheacker_logic::test_get_strdatetime_is_utc_iso8601_with_z_suffix` | 0.000 | **PASSED** |
| `test.test_web_cheacker_logic::test_update_notification_is_skipped_without_diff` | 0.001 | **PASSED** |
| `test.test_web_cheacker_logic::test_update_notification_is_skipped_unless_type_is_email[config0]` | 0.001 | **PASSED** |
| `test.test_web_cheacker_logic::test_update_notification_is_skipped_unless_type_is_email[config1]` | 0.001 | **PASSED** |
| `test.test_web_cheacker_logic::test_update_notification_sends_generated_html_with_images` | 0.001 | **PASSED** |
| `test.test_web_cheacker_logic::test_error_notification_requires_email_type_and_notify_on_error[config0]` | 0.000 | **PASSED** |
| `test.test_web_cheacker_logic::test_error_notification_requires_email_type_and_notify_on_error[config1]` | 0.000 | **PASSED** |
| `test.test_web_cheacker_logic::test_error_notification_requires_email_type_and_notify_on_error[config2]` | 0.000 | **PASSED** |
| `test.test_web_cheacker_logic::test_error_notification_requires_email_type_and_notify_on_error[config3]` | 0.001 | **PASSED** |
| `test.test_web_cheacker_logic::test_error_notification_is_skipped_for_empty_error_list` | 0.000 | **PASSED** |
| `test.test_web_cheacker_logic::test_error_notification_escapes_html_in_messages` | 0.000 | **PASSED** |
| `test.test_web_cheacker_logic::test_data_manager_starts_empty_with_required_columns_when_no_url_is_registered` | 0.009 | **PASSED** |
| `test.test_web_cheacker_logic::test_data_manager_loads_only_its_own_profile_with_default_values` | 0.016 | **PASSED** |
| `test.test_web_cheacker_logic::test_update_scan_result_stores_links_hash_selectors_type_and_new_url` | 0.014 | **PASSED** |
| `test.test_web_cheacker_logic::test_clear_scan_data_keeps_hash_but_forces_next_full_scan` | 0.016 | **PASSED** |
| `test.test_web_cheacker_logic::test_update_image_filename_stores_basename_only` | 0.014 | **PASSED** |
| `test.test_web_cheacker_logic::test_chk_diff_returns_only_urls_whose_hash_changed` | 0.017 | **PASSED** |
| `test.test_web_cheacker_logic::test_chk_diff_treats_first_scan_as_a_difference` | 0.014 | **PASSED** |
| `test.test_web_cheacker_logic::test_save_data_writes_only_changed_rows_and_stamps_their_run_code` | 0.021 | **PASSED** |
| `test.test_web_cheacker_logic::test_save_data_skips_the_database_when_nothing_changed` | 0.014 | **PASSED** |
| `test.test_web_cheacker_logic::test_save_data_keeps_urls_added_and_deleted_while_scanning` | 0.019 | **PASSED** |
| `test.test_web_cheacker_logic::test_save_data_persists_url_changes_from_redirects` | 0.015 | **PASSED** |
| `test.test_web_cheacker_logic::test_save_data_failure_leaves_database_unchanged_and_is_retried_next_time` | 0.018 | **PASSED** |
| `test.test_web_cheacker_logic::test_quick_scan_with_same_links_leaves_state_unchanged` | 0.017 | **PASSED** |
| `test.test_web_cheacker_logic::test_quick_scan_with_changed_links_updates_state` | 0.016 | **PASSED** |
| `test.test_web_cheacker_logic::test_full_scan_is_used_when_last_full_scan_is_four_days_old` | 0.016 | **PASSED** |
| `test.test_web_cheacker_logic::test_quick_failure_falls_back_to_full_scan` | 0.016 | **PASSED** |
| `test.test_web_cheacker_logic::test_full_scan_returning_none_records_error_and_clears_selectors` | 0.016 | **PASSED** |
| `test.test_web_cheacker_logic::test_full_scan_empty_result_page_records_error_and_keeps_hash` | 0.015 | **PASSED** |
| `test.test_web_cheacker_logic::test_first_scan_always_writes_state_even_if_hash_is_unchanged` | 0.016 | **PASSED** |
| `test.test_web_cheacker_logic::test_slow_scan_is_recorded_as_error_without_aborting` | 0.019 | **PASSED** |
| `test.test_web_cheacker_logic::test_full_scan_with_unchanged_hash_updates_selectors_type_and_url_without_diff` | 0.016 | **PASSED** |
| `test.test_web_cheacker_logic::test_quick_scan_with_unchanged_hash_persists_reordered_selectors` | 0.017 | **PASSED** |
| `test.test_web_type_chk::test_determine_watch_page_standard_pagination` | 0.001 | **PASSED** |
| `test.test_web_type_chk::test_determine_watch_page_on_last_page` | 0.000 | **PASSED** |
| `test.test_web_type_chk::test_determine_watch_page_relative_links` | 0.000 | **PASSED** |
| `test.test_web_type_chk::test_determine_watch_page_base_not_paginated` | 0.000 | **PASSED** |
| `test.test_web_type_chk::test_webtype_chk_integration` | 0.000 | **PASSED** |
| `test.test_web_type_chk::test_webtype_chk_on_last_page` | 0.000 | **PASSED** |
| `test.test_web_type_chk::test_webtype_chk_not_paginated` | 0.000 | **PASSED** |
| `test.test_web_type_chk::test_webtype_chk_not_paginated_no_links` | 0.000 | **PASSED** |
| `test.test_web_type_chk::test_web_type_distinct_members_are_not_equal` | 0.000 | **PASSED** |
| `test.test_web_type_chk::test_web_type_from_string_accepts_enum_instance_and_strings` | 0.000 | **PASSED** |
| `test.test_web_type_chk::test_non_pagination_word_ending_with_page_does_not_match[http://sample.com/homepage1]` | 0.000 | **PASSED** |
| `test.test_web_type_chk::test_non_pagination_word_ending_with_page_does_not_match[http://sample.com/mypage-2]` | 0.000 | **PASSED** |
| `test.test_web_type_chk::test_non_pagination_word_ending_with_page_does_not_match[http://sample.com/subpage/3]` | 0.000 | **PASSED** |
| `test.test_web_type_chk::test_paginated_base_ignores_non_pagination_links_like_homepage` | 0.000 | **PASSED** |
| `test.test_web_type_chk::test_determine_watch_page_excludes_external_domain_links` | 0.000 | **PASSED** |
| `test.test_web_type_chk::test_determine_watch_page_returns_none_when_only_external_domain_links` | 0.001 | **PASSED** |

</details>
