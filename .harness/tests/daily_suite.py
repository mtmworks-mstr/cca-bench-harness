"""Small, explicit suite for the default harness check; full discovery stays separate."""
from pathlib import Path
import sys
import unittest

TESTS = [
    "test_harness.ConfigAndStructureTests.test_local_config_merge_and_absence",
    "test_harness.ConfigAndStructureTests.test_local_config_protected_keys_and_environments",
    "test_harness.ConfigAndStructureTests.test_invalid_toml_is_actionable",
    "test_harness.ConfigAndStructureTests.test_missing_file_and_broken_link_are_reported",
    "test_harness.ConfigAndStructureTests.test_markdown_dirs_config_requires_safe_relative_paths",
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
]

# The deploy skill and its bridge are source-only, absent in deployed repositories.
deploy_tests = Path(__file__).resolve().parents[2] / ".agents/skills/harness-deploy/scripts/tests"
if deploy_tests.is_dir():
    sys.path.insert(0, str(deploy_tests))
    TESTS += [
        "test_deploy_harness.ManifestTests.test_invalid_paths_and_versions_are_rejected",
        "test_deploy_harness.PlanKindTests.test_conflict_stops_everything_even_for_dry_run",
        "test_deploy_harness.PlanKindTests.test_type_conflicts_stop_even_with_force",
        "test_deploy_harness.AntigravityDeployTests.test_initial_deploy_and_region_update_preserves_outside",
        "test_deploy_harness.AntigravityDeployTests.test_existing_gemini_merge_pending_and_edited_hooks_conflict_stops_writes",
    ]

if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromNames(TESTS)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(not result.wasSuccessful())
