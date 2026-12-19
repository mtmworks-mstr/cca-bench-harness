"""Small, explicit suite for the default harness check; full discovery stays separate."""
from pathlib import Path
import sys
import unittest

EXCLUDED_MODULES: dict[str, str] = {
    "test_codex_windows_ascii": "Windows 専用かつ実 PowerShell・実 git 起動が必須のため全件除外。",
    "test_harness_deploy": "配布元専用の unittest discover 橋渡しであり、daily_suite.py が test_deploy_harness を直接登録済みのため除外。",
}

SOURCE_ONLY_MODULES: frozenset[str] = frozenset({"test_harness_deploy"})

TESTS = [
    # 既存の部分登録モジュール群も、実シェル（bash / PowerShell）・並列処理（ThreadPoolExecutor）・OS/git 依存スキップを含むテストは除外。
    "test_harness.ConfigAndStructureTests.test_local_config_merge_and_absence",
    "test_harness.ConfigAndStructureTests.test_local_config_protected_keys_and_environments",
    "test_harness.ConfigAndStructureTests.test_invalid_toml_is_actionable",
    "test_harness.ConfigAndStructureTests.test_missing_file_and_broken_link_are_reported",
    "test_harness.ConfigAndStructureTests.test_markdown_dirs_config_requires_safe_relative_paths",
    "test_harness.ConfigAndStructureTests.test_cleanup_config_is_read_with_order_and_defaults",
    "test_harness.ConfigAndStructureTests.test_harness_toml_holds_no_cleanup_settings",
    "test_harness.ConfigAndStructureTests.test_missing_or_malformed_cleanup_file_is_reported",
    "test_harness.ConfigAndStructureTests.test_invalid_cleanup_values_are_rejected",
    "test_harness.ConfigAndStructureTests.test_invalid_cleanup_sections_are_rejected",
    "test_harness.ConfigAndStructureTests.test_local_cleanup_may_change_only_retention_values",
    "test_harness.ConfigAndStructureTests.test_time_budget_upper_bound_applies_to_local_override",
    "test_harness.ConfigAndStructureTests.test_local_cleanup_rejects_structural_changes",
    "test_harness.ConfigAndStructureTests.test_local_cleanup_rejects_other_tables",
    "test_harness.ConfigAndStructureTests.test_cleanup_in_harness_local_toml_points_to_cleanup_local_toml",
    "test_harness.ConfigAndStructureTests.test_local_cleanup_values_are_still_validated",
    "test_harness.SupportSkillsTests.test_valid_support_skill_passes",
    "test_harness.SupportSkillsTests.test_missing_skill_is_reported",
    "test_harness.AnchorTests.test_matching_anchor_passes_and_mismatch_is_reported",
    "test_harness.SearchTests.test_search_is_bounded_and_show_is_local",
    "test_harness.SearchTests.test_display_limit",
    "test_harness_environments.EnvironmentStructureTests.test_complete_repository_passes_for_every_selection",
    "test_harness_environments.EnvironmentStructureTests.test_unknown_environment_is_a_configuration_error",
    "test_harness_environments.EnvironmentStructureTests.test_read_only_role_must_deny_editing_tools",
    "test_harness_environments.EnvironmentStructureTests.test_antigravity_role_tools_and_read_only_restrictions",
    "test_harness_environments.EnvironmentStructureTests.test_antigravity_hooks_nocache_and_registrations",
    "test_harness_environments.EnvironmentStructureTests.test_antigravity_local_config_subset_and_protection",
    "test_claude_pretool_guard.ReadOnlyRoleTests.test_read_only_bash_allow_list",
    "test_claude_pretool_guard.ReadOnlyRoleTests.test_write_capable_tools_are_denied_for_read_only_roles",
    "test_claude_pretool_guard.ReadOnlyRoleTests.test_read_only_check_fails_closed_on_error_and_odd_input",
    "test_claude_pretool_guard.RuleTests.test_prompt_and_forbidden_rules_apply_to_every_role",
    "test_codex_pretool_guard.GuardTests.test_configured_rule_and_token_boundary",
    "test_memory_build.GenerationTests.test_index_has_only_active_records_and_memory_has_all",
    "test_memory_build.GenerationTests.test_broken_front_matter_and_unreadable_records_do_not_stop_generation",
    "test_memory_build.WriteOrderAndFailureTests.test_links_are_checked_before_anything_is_written",
    "test_memory_context.MemoryContextTests.test_start_events_and_missing",
    "test_memory_context.MemoryContextTests.test_state_write_failure_emits_nothing",
    "test_memory_context.MemoryContextTests.test_overflow_never_injects_a_partial_index",
    "test_compact_plus.CompactPlusTests.test_git_branch_normal_uses_hook_root_and_bounded_subprocess",
    "test_compact_plus.CompactPlusTests.test_git_branch_failures_return_none_without_retry",
    "test_compact_plus.CompactPlusTests.test_untrusted_identity_and_child_guard_do_not_touch_state",
    "test_compact_plus.CompactPlusTests.test_bad_backend_output_and_schema_preserve_checkpoint",
    "test_antigravity_pretool_guard.FileToolTests.test_sensitive_paths_are_denied_for_file_tools",
    "test_antigravity_pretool_guard.FileToolTests.test_allowed_paths_are_not_denied_for_file_tools",
    "test_antigravity_pretool_guard.RunCommandSecretTests.test_sensitive_paths_in_windows_and_posix_commands_are_denied",
    "test_antigravity_pretool_guard.RuleTests.test_rule_decisions_priority_alternatives_and_separators",
    "test_antigravity_memory_context.SessionStartTests.test_start_builds_index_and_emits_strict_inject_steps",
    "test_antigravity_memory_context.PreInvocationTests.test_invocation_zero_emits_once_and_nonzero_skips",
    "test_antigravity_memory_context.StopTests.test_nudge_on_nth_turn_and_guards",
    "test_antigravity_memory_context.StopTests.test_work_signal_summary_reset_and_state_write_first",
    # test_venv_notice: ShellScriptTests / PowerShellScriptTests / CodexWindowsCommandTests は実シェル・OS/git スキップのため除外。
    # RegistrationTests はテンプレート固有初期構成のため開発元限定ブロックへ配置。
    "test_venv_notice.ScriptFileTests.test_scripts_have_no_carriage_return",
    "test_venv_notice.ScriptFileTests.test_scripts_use_no_external_command_or_uv_sync",
    # test_claude_compact_plus: 実 git・実 bash・並列処理（ThreadPoolExecutor）・OS スキップを含むテストを除外。
    "test_claude_compact_plus.ClaudeCompactPlusTests.test_precompact_saves_recoverable_backup_and_schema_state",
    "test_claude_compact_plus.ClaudeCompactPlusTests.test_untrusted_identity_and_recursion_guard_do_not_touch_state",
    "test_claude_compact_plus.ClaudeCompactPlusTests.test_backend_uses_safe_claude_cli_flags_and_parses_structured_output",
    "test_claude_compact_plus.ClaudeCompactPlusTests.test_bad_backend_output_and_schema_preserve_checkpoint",
    # test_memory_stop: 全件インプロセス・OS 非依存のため代表 4 件を選定。
    "test_memory_stop.StopTests.test_nudge_on_nth_turn_with_both_formats",
    "test_memory_stop.StopTests.test_stop_hook_active_and_agent_id_are_not_counted",
    "test_memory_stop.WorkSignalTests.test_claude_edit_on_first_turn_nudges",
    "test_memory_stop.WorkSignalTests.test_codex_signs",
    # test_subagent_history: 並列処理（ThreadPoolExecutor）・実 POSIX シェル・実 git・OS スキップを含むテストを除外。
    "test_subagent_history.HistoryTests.test_failure_and_prompt_quoting",
    # test_claude_subagent_history: 並列処理（ThreadPoolExecutor）・実 bash・実 git・OS スキップを含むテストを除外。
    "test_claude_subagent_history.ClaudeHistoryTests.test_backslash_windows_transcript_path_is_stored_as_received",
    "test_claude_subagent_history.ClaudeHistoryTests.test_failure_and_prompt_quoting",
    # test_agent_dispatch_discovery: 全件オフライン・OS 非依存のため代表 3 件を選定。
    "test_agent_dispatch_discovery.DiscoveryTests.test_config_env_and_path_are_deduplicated",
    "test_agent_dispatch_discovery.DiscoveryTests.test_empty_and_invalid_config",
    "test_agent_dispatch_discovery.DiscoveryTests.test_invalid_manifest_and_script_are_not_recommended",
    # test_agent_dispatch_guard: Windows 専用の test_windows_hold_blocks_writes_and_delete（@unittest.skipUnless(os.name == 'nt', ...)）を除外。
    "test_agent_dispatch_guard.GuardTests.test_probe_features_and_failure",
    "test_agent_dispatch_guard.GuardTests.test_output_timeout_refused",
    "test_agent_dispatch_guard.GuardTests.test_invalid_digest_and_path",
    # test_agent_dispatch: real=True（実 git・実サブプロセス起動）および OS 権限依存スキップを含む結合テストを除外し、real=False の代表 4 件を選定。
    "test_agent_dispatch.D1SelectionAndInstructions.test_detect_offers_only_the_other_cli_in_both_directions",
    "test_agent_dispatch.D2PreflightVerification.test_mismatch_missing_and_unconfirmed_values_stop_before_main",
    "test_agent_dispatch.D3StateAndSafety.test_state_path_front_matter_and_turns",
    "test_agent_dispatch.HistoryLayout.test_state_is_stored_by_parent_and_target_in_both_directions",
    # test_cleanup_logs: モジュール全体を登録。実 shell・並列処理は無く、使う実 git は一時 fixture の `git init`/`git add` だけで、
    # K15（追跡済みファイルの保護）により削除の検証に必須。git が無い環境ではクラス単位の skipUnless でスキップされ、
    # リンク（junction/symlink）・Windows 専用のテストも作成不可・OS 条件でスキップ理由つきでスキップされるため除外理由に当たらない。
    "test_cleanup_logs",
    # 分類漏れ・配布先互換・git 非起動検査
    "test_daily_suite.DailySuiteCoverageTests.test_all_managed_test_modules_are_classified",
    "test_daily_suite.DailySuiteCoverageTests.test_deployed_repo_ignores_user_tests_and_source_only_exclusions",
    "test_daily_suite.DailySuiteCoverageTests.test_agent_dispatch_daily_tests_do_not_invoke_git",
]

# The deploy skill and its bridge are source-only, absent in deployed repositories.
# RegistrationTests inspects template-specific Hook ordering/keys and can conflict with custom Hooks in deployed repos.
deploy_tests = Path(__file__).resolve().parents[2] / ".agents/skills/harness-deploy/scripts/tests"
if deploy_tests.is_dir():
    sys.path.insert(0, str(deploy_tests))
    TESTS += [
        "test_deploy_harness.ManifestTests.test_invalid_paths_and_versions_are_rejected",
        "test_deploy_harness.PlanKindTests.test_conflict_stops_everything_even_for_dry_run",
        "test_deploy_harness.PlanKindTests.test_type_conflicts_stop_even_with_force",
        "test_deploy_harness.AntigravityDeployTests.test_initial_deploy_and_region_update_preserves_outside",
        "test_deploy_harness.AntigravityDeployTests.test_existing_gemini_merge_pending_and_edited_hooks_conflict_stops_writes",
        "test_venv_notice.RegistrationTests.test_claude_groups_are_last_entries",
        "test_venv_notice.RegistrationTests.test_codex_groups_are_last_entries",
        "test_venv_notice.RegistrationTests.test_antigravity_key_is_separate_and_session_start_only",
    ]

if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromNames(TESTS)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(not result.wasSuccessful())
