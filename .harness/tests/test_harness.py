"""Observable behavior of the local harness commands."""

from __future__ import annotations

import contextlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[2]
HARNESS = ROOT / ".harness"
sys.path.insert(0, str(HARNESS / "scripts"))
import harness  # noqa: E402
import inspect_repo  # noqa: E402


def config_text(markdown_dirs: str | None = "[]", exclude_paths: str | None = None, support_skills: str | None = None) -> str:
    """検査に必要な最小の harness.toml。値は TOML の記述で渡し、None なら行ごと省く。"""
    search = ['include = ["*.md"]', 'exclude_dirs = [".git"]', "max_files = 1", "max_file_bytes = 1", "context_lines = 1", "max_output_chars = 1"]
    if exclude_paths is not None:
        search.append(f"exclude_paths = {exclude_paths}")
    structure = ['required_files = ["AGENTS.md"]', 'skills = ["example"]']
    if markdown_dirs is not None:
        structure.append(f"markdown_dirs = {markdown_dirs}")
    if support_skills is not None:
        structure.append(f"support_skills = {support_skills}")
    checks = ["timeout_seconds = 1", "max_output_chars = 1", 'log_dir = "logs"']
    lines = ["[search]", *search, "", "[structure]", *structure, "", "[checks]", *checks, "", "[[checks.commands]]", 'name = "unit"', 'argv = ["python"]']
    return "\n".join(lines) + "\n"


class ConfigAndStructureTests(unittest.TestCase):
    def test_local_config_merge_and_absence(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / harness.CONFIG
            path.parent.mkdir(parents=True)
            path.write_text(config_text(exclude_paths='["base-path"]', support_skills='["base-support"]') + '''
[structure.codex]
required_files = ["base-codex"]
[structure.claude]
required_files = ["base-claude"]
wrapper_skills = ["base-wrapper"]
read_only_roles = ["base-role"]
[structure.shared_content]
files = ["base-file"]
forbidden = ["base-forbidden"]
[extra.deep]
keep = "base"
replace = "base"
''', encoding="utf-8")
            before = harness.load_config(root)
            self.assertEqual([".git"], before["search"]["exclude_dirs"])
            (root / harness.LOCAL_CONFIG).write_text('''
[search]
exclude_dirs = ["local-dir"]
exclude_paths = ["local-path"]
max_files = 7
[structure]
markdown_dirs = ["local-docs"]
required_files = ["local-file"]
skills = ["local-skill"]
support_skills = ["local-support"]
[structure.codex]
required_files = ["local-codex"]
[structure.claude]
required_files = ["local-claude"]
wrapper_skills = ["local-wrapper"]
[structure.shared_content]
files = ["local-pattern"]
[extra.deep]
replace = "local"
added = "local"
[[checks.commands]]
name = "local"
argv = ["python"]
''', encoding="utf-8")
            merged = harness.load_config(root)
            for section, key, expected in (
                ("search", "exclude_dirs", [".git", "local-dir"]),
                ("search", "exclude_paths", ["base-path", "local-path"]),
                ("structure", "markdown_dirs", ["local-docs"]),
                ("structure", "required_files", ["AGENTS.md", "local-file"]),
                ("structure", "skills", ["example", "local-skill"]),
                ("structure", "support_skills", ["base-support", "local-support"]),
            ):
                self.assertEqual(expected, merged[section][key], key)
            for section, key, expected in (
                ("codex", "required_files", ["base-codex", "local-codex"]),
                ("claude", "required_files", ["base-claude", "local-claude"]),
                ("claude", "wrapper_skills", ["base-wrapper", "local-wrapper"]),
                ("shared_content", "files", ["base-file", "local-pattern"]),
            ):
                self.assertEqual(expected, merged["structure"][section][key], key)
            self.assertEqual(["unit", "local"], [item["name"] for item in merged["checks"]["commands"]])
            self.assertEqual(7, merged["search"]["max_files"])
            self.assertEqual({"keep": "base", "replace": "local", "added": "local"}, merged["extra"]["deep"])

    def test_local_config_protected_keys_and_environments(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / harness.CONFIG
            path.parent.mkdir(parents=True)
            path.write_text(config_text().replace('[structure]\n', '[structure]\nenvironments = ["codex", "claude"]\n') + '''
[structure.claude]
read_only_roles = ["reader"]
[structure.shared_content]
files = ["*.md"]
forbidden = ["forbidden"]
''', encoding="utf-8")
            local = root / harness.LOCAL_CONFIG
            for content, key in (
                ('[structure.claude]\nread_only_roles = ["reader"]\n', "structure.claude.read_only_roles"),
                ('[structure.shared_content]\nforbidden = ["forbidden"]\n', "structure.shared_content.forbidden"),
                ('[structure]\nenvironments = []\n', "structure.environments"),
                ('[structure]\nenvironments = ["other"]\n', "structure.environments"),
                ('[structure]\nenvironments = ["codex", "other"]\n', "structure.environments"),
                ('[structure]\nenvironments = "codex"\n', "structure.environments"),
                ('[search]\nexclude_dirs = "wrong"\n', "search.exclude_dirs"),
            ):
                with self.subTest(content=content):
                    local.write_text(content, encoding="utf-8")
                    with self.assertRaisesRegex(harness.HarnessError, key.replace(".", r"\.")):
                        harness.load_config(root)
            local.write_text('[structure]\nenvironments = ["codex"]\n', encoding="utf-8")
            self.assertEqual(["codex"], harness.load_config(root)["structure"]["environments"])

    CLEANUP_BASE = '''
[cleanup]
enabled = false
default_days = 30
interval_hours = 24
time_budget_seconds = 4
[cleanup.targets.first]
path = "state/first"
pattern = "*"
keep_latest = 2
unit_lock = "{unit}/.lock"
[cleanup.targets.second]
path = "state/second"
pattern = "*.lock"
days = 1
orphan_unless_exists = "x/{stem}"
group_regex = '^([0-9a-f]{4})\\.json$'
'''

    def _cleanup_root(self, temporary: str, extra: str = "") -> Path:
        root = Path(temporary)
        path = root / harness.CONFIG
        path.parent.mkdir(parents=True)
        path.write_text(config_text(), encoding="utf-8")
        (root / harness.CLEANUP_CONFIG).write_text(self.CLEANUP_BASE + extra, encoding="utf-8")
        return root

    def test_cleanup_config_is_read_with_order_and_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            cleanup = harness.load_cleanup_config(self._cleanup_root(temporary))
            self.assertIs(False, cleanup["enabled"])
            self.assertEqual((30, 24, 4), (cleanup["default_days"], cleanup["interval_hours"], cleanup["time_budget_seconds"]))
            self.assertEqual(["first", "second"], list(cleanup["targets"]))
            self.assertNotIn("days", cleanup["targets"]["first"])
            self.assertEqual(1, cleanup["targets"]["second"]["days"])
            self.assertEqual("{unit}/.lock", cleanup["targets"]["first"]["unit_lock"])
        config = harness.load_cleanup_config(ROOT)
        self.assertIsInstance(config["enabled"], bool)  # the shipped value is a rollout switch; do not pin it
        self.assertEqual(
            ["harness-results", "deploy-backup", "compact-plus", "agent-dispatch-history",
             "agent-dispatch-requests", "agent-dispatch-locks", "subagent-history", "memory-context"],
            list(config["targets"]),
        )
        self.assertEqual("self", config["targets"]["deploy-backup"]["time_basis"])
        self.assertEqual(1, config["targets"]["agent-dispatch-requests"]["days"])
        self.assertEqual(3, config["targets"]["deploy-backup"]["keep_latest"])
        self.assertEqual(r"^([0-9a-f]{64})(?:-stop)?\.(?:json|lock)$", config["targets"]["memory-context"]["group_regex"])
        required = harness.load_config(ROOT)["structure"]["required_files"]
        self.assertIn(".harness/scripts/cleanup_logs.py", required)
        self.assertIn(".harness/config/cleanup.toml", required)

    def test_harness_toml_holds_no_cleanup_settings(self) -> None:
        raw = harness.tomllib.loads((ROOT / harness.CONFIG).read_text(encoding="utf-8"))
        self.assertNotIn("cleanup", raw)
        self.assertNotIn("cleanup", harness.load_config(ROOT))
        text = (ROOT / harness.CONFIG).read_text(encoding="utf-8")
        self.assertEqual(
            [".harness/scripts/cleanup_logs.py", ".harness/config/cleanup.toml"],
            [line.strip().strip(",").strip('"') for line in text.splitlines() if "cleanup" in line],
        )

    def test_missing_or_malformed_cleanup_file_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / harness.CLEANUP_CONFIG).parent.mkdir(parents=True)
            with self.assertRaisesRegex(harness.HarnessError, "設定ファイルがありません"):
                harness.load_cleanup_config(root)
            for content, key in (("not = [valid", "TOML"), ("x = 1\n", "cleanup"), ("[other]\na = 1\n", "other")):
                with self.subTest(content=content):
                    (root / harness.CLEANUP_CONFIG).write_text(content, encoding="utf-8")
                    with self.assertRaisesRegex(harness.HarnessError, key):
                        harness.load_cleanup_config(root)

    def test_invalid_cleanup_values_are_rejected(self) -> None:
        cases = (
            ("days = 0", "first", "days"),
            ("days = true", "first", "days"),
            ('days = "30"', "first", "days"),
            ('path = "../outside"', "first", "path"),
            ('path = "/abs"', "first", "path"),
            ('pattern = "a/../b"', "first", "pattern"),
            ('pattern = "..\\\\b"', "first", "pattern"),
            ('group_regex = "([0-9"', "first", "group_regex"),
            ('orphan_unless_exists = "x/y"', "first", "orphan_unless_exists"),
            ('orphan_unless_exists = "../{stem}"', "first", "orphan_unless_exists"),
            ('unit_lock = "../x.lock"', "first", "unit_lock"),
            ('time_basis = "tree"', "first", "time_basis"),
            ('exclude = "x"', "first", "exclude"),
            ("keep_latest = 0", "first", "keep_latest"),
            ('enabled = "yes"', "first", "enabled"),
            ("unknown_key = 1", "first", "未知のキー"),
        )
        for line, _target, key in cases:
            with self.subTest(line=line):
                name = line.split(" = ")[0]
                base = [] if name in ("path", "pattern") else ['path = "state/bad"', 'pattern = "*"']
                section = "\n[cleanup.targets.bad]\n" + "\n".join([*base, line]) + "\n"
                with tempfile.TemporaryDirectory() as temporary:
                    root = self._cleanup_root(temporary, section)
                    if name in ("path", "pattern"):
                        other = 'pattern = "*"' if name == "path" else 'path = "state/bad"'
                        (root / harness.CLEANUP_CONFIG).write_text(
                            self.CLEANUP_BASE + f"\n[cleanup.targets.bad]\n{other}\n{line}\n", encoding="utf-8")
                    with self.assertRaisesRegex(harness.HarnessError, key):
                        harness.load_cleanup_config(root)

    def test_invalid_cleanup_sections_are_rejected(self) -> None:
        for old, new, key in (
            ("enabled = false\n", "enabled = 0\n", "cleanup.enabled"),
            ("default_days = 30\n", "default_days = 0\n", "cleanup.default_days"),
            ("interval_hours = 24\n", "interval_hours = -1\n", "cleanup.interval_hours"),
            ("time_budget_seconds = 4\n", 'time_budget_seconds = "4"\n', "cleanup.time_budget_seconds"),
            ("time_budget_seconds = 4\n", "time_budget_seconds = 4\nextra = 1\n", "未知のキー"),
            ("time_budget_seconds = 4\n", "time_budget_seconds = 9\n", "cleanup.time_budget_seconds は 8 以下"),
        ):
            with self.subTest(new=new):
                with tempfile.TemporaryDirectory() as temporary:
                    root = self._cleanup_root(temporary)
                    path = root / harness.CLEANUP_CONFIG
                    path.write_text(path.read_text(encoding="utf-8").replace(old, new, 1), encoding="utf-8")
                    with self.assertRaisesRegex(harness.HarnessError, key):
                        harness.load_cleanup_config(root)

    def test_local_cleanup_may_change_only_retention_values(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = self._cleanup_root(temporary)
            local = root / harness.CLEANUP_LOCAL_CONFIG
            local.write_text('''
[cleanup]
enabled = true
default_days = 10
interval_hours = 12
time_budget_seconds = 2
[cleanup.targets.first]
days = 5
enabled = false
keep_latest = 7
[cleanup.targets.second]
days = 2
''', encoding="utf-8")
            cleanup = harness.load_cleanup_config(root)
            self.assertEqual((True, 10, 12, 2), (cleanup["enabled"], cleanup["default_days"], cleanup["interval_hours"], cleanup["time_budget_seconds"]))
            self.assertEqual((5, False, 7), tuple(cleanup["targets"]["first"][key] for key in ("days", "enabled", "keep_latest")))
            self.assertEqual(2, cleanup["targets"]["second"]["days"])
            self.assertEqual("state/first", cleanup["targets"]["first"]["path"])

    def test_time_budget_upper_bound_applies_to_local_override(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = self._cleanup_root(temporary)
            local = root / harness.CLEANUP_LOCAL_CONFIG
            local.write_text("[cleanup]\ntime_budget_seconds = 8\n", encoding="utf-8")
            self.assertEqual(8, harness.load_cleanup_config(root)["time_budget_seconds"])
            local.write_text("[cleanup]\ntime_budget_seconds = 9\n", encoding="utf-8")
            with self.assertRaisesRegex(harness.HarnessError, "time_budget_seconds は 8 以下"):
                harness.load_cleanup_config(root)

    def test_local_cleanup_rejects_structural_changes(self) -> None:
        cases = (
            ('[cleanup.targets.first]\npath = "state/other"\n', "path"),
            ('[cleanup.targets.first]\npattern = "**"\n', "pattern"),
            ('[cleanup.targets.first]\nunit_lock = "x.lock"\n', "unit_lock"),
            ('[cleanup.targets.second]\ntime_basis = "self"\n', "time_basis"),
            ('[cleanup.targets.second]\ngroup_regex = "(a)"\n', "group_regex"),
            ('[cleanup.targets.second]\norphan_unless_exists = "{stem}"\n', "orphan_unless_exists"),
            ('[cleanup.targets.first]\nexclude = ["a"]\n', "exclude"),
            ('[cleanup.targets.first]\nprune_empty_parents = 1\n', "prune_empty_parents"),
            ('[cleanup.targets.first]\nunit = "x"\n', "unit"),
            ('[cleanup.targets.added]\npath = "state/x"\npattern = "*"\n', "added"),
            ('[cleanup.targets.added]\ndays = 1\n', "added"),
            ('[cleanup]\ntargets = 1\n', "targets"),
            ('[cleanup]\nunknown = 1\n', "unknown"),
            ('[cleanup]\nbogus = 1\n', "cleanup.bogus"),
            ('[cleanup.bogus]\nx = 1\n', "cleanup.bogus"),
            ('[cleanup.targets.first]\nbogus = 1\n', "first.bogus"),
            ('[cleanup.targets.second]\nbogus = 1\n', "second.bogus"),
            ('[cleanup.targets]\nfirst = 1\n', "first"),
        )
        for content, key in cases:
            with self.subTest(content=content):
                with tempfile.TemporaryDirectory() as temporary:
                    root = self._cleanup_root(temporary)
                    (root / harness.CLEANUP_LOCAL_CONFIG).write_text(content, encoding="utf-8")
                    with self.assertRaisesRegex(harness.HarnessError, key):
                        harness.load_cleanup_config(root)

    def test_local_cleanup_rejects_other_tables(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = self._cleanup_root(temporary)
            (root / harness.CLEANUP_LOCAL_CONFIG).write_text("[search]\nmax_files = 1\n", encoding="utf-8")
            with self.assertRaisesRegex(harness.HarnessError, "search"):
                harness.load_cleanup_config(root)
            (root / harness.CLEANUP_LOCAL_CONFIG).write_text("not = [valid", encoding="utf-8")
            with self.assertRaisesRegex(harness.HarnessError, "ローカル設定"):
                harness.load_cleanup_config(root)

    def test_cleanup_in_harness_local_toml_points_to_cleanup_local_toml(self) -> None:
        for content in ("[cleanup]\nenabled = true\n", "[cleanup.targets.first]\ndays = 1\n"):
            with self.subTest(content=content):
                with tempfile.TemporaryDirectory() as temporary:
                    root = self._cleanup_root(temporary)
                    (root / harness.LOCAL_CONFIG).write_text(content, encoding="utf-8")
                    with self.assertRaisesRegex(harness.HarnessError, "cleanup.local.toml"):
                        harness.load_config(root)

    def test_local_cleanup_values_are_still_validated(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = self._cleanup_root(temporary)
            (root / harness.CLEANUP_LOCAL_CONFIG).write_text("[cleanup.targets.first]\ndays = 0\n", encoding="utf-8")
            with self.assertRaisesRegex(harness.HarnessError, "days"):
                harness.load_cleanup_config(root)

    def test_invalid_toml_is_actionable(self) -> None:
        with mock.patch.object(harness, "CONFIG", Path(".harness/tests/fixtures/invalid.toml")):
            with self.assertRaisesRegex(harness.HarnessError, "TOML"):
                harness.load_config(ROOT)

    def test_missing_file_and_broken_link_are_reported(self) -> None:
        root = HARNESS / "tests/fixtures/broken_repo"
        config = {"structure": {"markdown_dirs": [], "required_files": ["AGENTS.md", "missing.md"], "skills": []}}
        problems = harness.validate_structure(root, config)
        self.assertTrue(any("必要なファイル" in problem for problem in problems))
        self.assertTrue(any("参照先" in problem for problem in problems))

    def test_extra_markdown_dirs_are_checked_for_links(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "AGENTS.md").write_text("# Instructions\n", encoding="utf-8")
            notes = root / "extra-notes/sub"
            notes.mkdir(parents=True)
            (notes / "extra.md").write_text("[missing](missing.md)\n", encoding="utf-8")
            config = {"structure": {"markdown_dirs": ["extra-notes"], "required_files": ["AGENTS.md"], "skills": []}}
            problems = harness.validate_structure(root, config)
            self.assertTrue(any("extra.md" in item and "missing.md" in item for item in problems))

    def test_repository_docs_are_recursive_but_project_docs_are_outside_structure_scan(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "AGENTS.md").write_text("# Instructions\n", encoding="utf-8")
            repository_doc = root / ".repository-docs/operations/nested/procedure.md"
            repository_doc.parent.mkdir(parents=True)
            repository_doc.write_text("[missing](missing.md)\n", encoding="utf-8")
            project_doc = root / "docs/project.md"
            project_doc.parent.mkdir(parents=True)
            project_doc.write_text("[missing](missing.md)\n", encoding="utf-8")
            config = {"structure": {"markdown_dirs": [".repository-docs"], "required_files": ["AGENTS.md"], "skills": []}}
            problems = harness.validate_structure(root, config)
            self.assertTrue(any("procedure.md" in item and "missing.md" in item for item in problems))
            self.assertFalse(any("project.md" in item for item in problems))

    def test_markdown_dirs_config_requires_safe_relative_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config_path = root / harness.CONFIG
            config_path.parent.mkdir(parents=True)
            cases = (
                (None, "markdown_dirs"),
                ('"wrong"', "markdown_dirs"),
                ("[1]", "markdown_dirs"),
                ('["ok", ""]', "markdown_dirs"),
                ('["   "]', "markdown_dirs"),
                ('["/absolute"]', "相対パス"),
                ('["../outside"]', "リポジトリ外"),
                ('["."]', "ルート"),
                ('["a/.."]', "ルート"),
            )
            for value, message in cases:
                with self.subTest(message=message, value=value):
                    config_path.write_text(config_text(markdown_dirs=value), encoding="utf-8")
                    with self.assertRaisesRegex(harness.HarnessError, message):
                        harness.load_config(root)
            config_path.write_text(config_text(markdown_dirs="[]"), encoding="utf-8")
            self.assertEqual([], harness.load_config(root)["structure"]["markdown_dirs"])

    def test_markdown_dirs_require_existing_directories(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "AGENTS.md").write_text("# Instructions\n", encoding="utf-8")
            (root / "file.md").write_text("# File\n", encoding="utf-8")
            config = {"structure": {"markdown_dirs": ["missing", "file.md"], "required_files": ["AGENTS.md"], "skills": []}}
            problems = harness.validate_structure(root, config)
            self.assertEqual(2, sum("Markdown 走査先ディレクトリ" in item for item in problems))

    def test_markdown_dirs_scan_configured_depth_and_skip_unlisted_tree(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "AGENTS.md").write_text("# Instructions\n", encoding="utf-8")
            for relative in ("custom/deep/guide.md", "unlisted/guide.md"):
                path = root / relative
                path.parent.mkdir(parents=True)
                path.write_text("[missing](missing.md)\n", encoding="utf-8")
            config = {"structure": {"markdown_dirs": ["custom"], "required_files": ["AGENTS.md"], "skills": []}}
            problems = harness.validate_structure(root, config)
            self.assertEqual(1, len(problems))
            self.assertIn("custom/deep/guide.md", problems[0])

    def test_empty_markdown_dirs_still_check_required_markdown_and_skills(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            required = root / "AGENTS.md"
            required.write_text("[missing](missing.md)\n", encoding="utf-8")
            skill = root / ".agents/skills/example/SKILL.md"
            skill.parent.mkdir(parents=True)
            skill.write_text("---\nname: example\ndescription: Example\n---\n[missing](missing.md)\n", encoding="utf-8")
            # Isolate link validation from agent registration in this synthetic repository.
            config = {"structure": {"markdown_dirs": [], "required_files": ["AGENTS.md"], "skills": ["example"]}}
            with mock.patch.object(harness, "validate_agents", return_value=[]):
                problems = harness.validate_structure(root, config)
            self.assertEqual(2, len(problems))
            self.assertTrue(any("AGENTS.md" in item for item in problems))
            self.assertTrue(any("SKILL.md" in item for item in problems))

    def test_overlapping_markdown_sources_report_once(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            document = root / "docs/nested/guide.md"
            document.parent.mkdir(parents=True)
            document.write_text("[missing](missing.md)\n", encoding="utf-8")
            skill = root / ".agents/skills/example/SKILL.md"
            skill.parent.mkdir(parents=True)
            skill.write_text("---\nname: example\ndescription: Example\n---\n[missing](missing.md)\n", encoding="utf-8")
            config = {"structure": {"markdown_dirs": ["docs", "docs/nested", "docs", ".agents"], "required_files": ["docs/nested/guide.md"], "skills": ["example"]}}
            with mock.patch.object(harness, "validate_agents", return_value=[]):
                problems = harness.validate_structure(root, config)
            self.assertEqual(2, len(problems))
            self.assertEqual(1, sum("guide.md" in item for item in problems))
            self.assertEqual(1, sum("SKILL.md" in item for item in problems))

    def test_exclude_paths_rejects_invalid_values(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config_path = root / ".harness/config/harness.toml"
            config_path.parent.mkdir(parents=True)
            for value in ('["../outside"]', '["/absolute"]', '[""]', '"wrong"', '["."]', '["a/.."]'):
                with self.subTest(value=value):
                    config_path.write_text(config_text(exclude_paths=value), encoding="utf-8")
                    with self.assertRaises(harness.HarnessError):
                        harness.load_config(root)

    def test_exclude_paths_are_normalized_for_search_and_show(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config_path = root / harness.CONFIG
            config_path.parent.mkdir(parents=True)
            for value in ("./.harness/state/skills", "other/../.harness/state/skills"):
                with self.subTest(value=value):
                    config_path.write_text(config_text(exclude_paths=f'["{value}"]'), encoding="utf-8")
                    search_config = harness.load_config(root)["search"]
                    self.assertEqual([".harness/state/skills"], search_config["exclude_paths"])
                    path = root / ".harness/state/skills/runtime.md"
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text("needle-template\n", encoding="utf-8")
                    self.assertEqual(([], False), inspect_repo.search(root, search_config, "needle-template"))
                    with self.assertRaisesRegex(harness.HarnessError, "除外"):
                        inspect_repo.show(root, search_config, ".harness/state/skills/runtime.md", 1)

    def test_real_config_excludes_runtime_state_but_not_shared_memory(self) -> None:
        """実リポジトリの harness.toml で、.harness/state/ の実行時領域は検索・表示から除かれ、共有記録は従来どおり対象になる。"""
        runtime = (
            ".harness/state/skills/agent-dispatch/agents.json.md",
            ".harness/state/subagent-history/codex/records/r.md",
            ".harness/state/compact-plus/codex/threads/k/summary.md",
            ".harness/state/memory/context/codex/note.md",
            ".harness/state/memory/index/delegate-implement.md",
        )
        shared = ".harness/state/memory/long-term/2026/12/m-fixture.md"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config_path = root / harness.CONFIG
            config_path.parent.mkdir(parents=True)
            config_path.write_bytes((ROOT / harness.CONFIG).read_bytes())
            for rel in (*runtime, shared):
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("needle-state\n", encoding="utf-8")
            search_config = harness.load_config(root)["search"]
            for rel in runtime:
                self.assertTrue(inspect_repo._excluded(Path(rel), search_config), rel)
                with self.subTest(show=rel):
                    with self.assertRaisesRegex(harness.HarnessError, "除外"):
                        inspect_repo.show(root, search_config, rel, 1)
            found, _ = inspect_repo.search(root, search_config, "needle-state")
            self.assertEqual([shared], [hit.path for hit in found])

    def test_codex_agent_registration_and_invalid_toml(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = root / ".codex/config.toml"
            config.parent.mkdir(parents=True)
            config.write_text("[agents]\nenabled = true\n", encoding="utf-8")
            roles = ("investigate", "implement", "review", "verify")
            for role in roles:
                agent = root / f".codex/agents/{role}.toml"
                agent.parent.mkdir(parents=True, exist_ok=True)
                agent.write_text(f'name = "{role}"\ndescription = "Example"\ndeveloper_instructions = "Work"\n', encoding="utf-8")
            self.assertEqual([], harness.validate_agents(root, [f"delegate-{role}" for role in roles]))
            config.write_text("[agents\n", encoding="utf-8")
            self.assertTrue(any("Codex 設定を読めません" in problem for problem in harness.validate_agents(root, roles)))

    def test_missing_or_invalid_agent_definition_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = root / ".codex/config.toml"
            config.parent.mkdir(parents=True)
            config.write_text("[agents]\nenabled = true\n", encoding="utf-8")
            agent = root / ".codex/agents/investigate.toml"
            agent.parent.mkdir()
            check = lambda: harness.validate_agents(root, ["delegate-investigate"])
            self.assertTrue(any("エージェント定義がありません" in p for p in check()))
            agent.write_text("not = [valid", encoding="utf-8")
            self.assertTrue(any("エージェント定義を読めません" in p for p in check()))
            agent.write_text('name = "other"\ndescription = "Example"\ndeveloper_instructions = "Work"\n', encoding="utf-8")
            self.assertTrue(any("エージェント名" in p for p in check()))
            for field in ("name", "description", "developer_instructions"):
                with self.subTest(missing=field):
                    fields = {"name": "investigate", "description": "Example", "developer_instructions": "Work"}
                    del fields[field]
                    agent.write_text("".join(f'{key} = "{value}"\n' for key, value in fields.items()), encoding="utf-8")
                    self.assertTrue(any(field in p for p in check()))
            agent.write_text('name = "investigate"\ndescription = "Example"\ndeveloper_instructions = "Work"\n', encoding="utf-8")
            config.write_text('[agents]\n[agents.investigate]\ndescription = "Legacy"\n', encoding="utf-8")
            self.assertTrue(any("旧役割登録" in p for p in check()))


class SupportSkillsTests(unittest.TestCase):
    """support_skills は役割を持たない Skill の SKILL.md と references を検査する（役割の検査はかけない）。"""

    def write_skill(self, root: Path, name: str, body: str = "", frontmatter: str | None = None) -> Path:
        skill = root / ".agents/skills" / name / "SKILL.md"
        skill.parent.mkdir(parents=True, exist_ok=True)
        head = frontmatter if frontmatter is not None else f"---\nname: {name}\ndescription: Example\n---\n"
        skill.write_text(head + body, encoding="utf-8")
        return skill

    def problems(self, root: Path, support: list[str]) -> list[str]:
        config = {"structure": {"markdown_dirs": [], "required_files": [], "skills": [], "support_skills": support}}
        return harness.validate_structure(root, config)

    def test_load_config_validates_support_skills(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config_path = root / harness.CONFIG
            config_path.parent.mkdir(parents=True)
            cases = (
                ('"wrong"', "support_skills"),
                ('[""]', "support_skills"),
                ("[1]", "support_skills"),
                ('["Bad_Name"]', "Skill 名"),
                ('["example"]', "重複"),
            )
            for value, message in cases:
                with self.subTest(value=value):
                    config_path.write_text(config_text(support_skills=value), encoding="utf-8")
                    with self.assertRaisesRegex(harness.HarnessError, message):
                        harness.load_config(root)
            # キーの欠落は許す（導入先の既存設定を壊さない）。
            config_path.write_text(config_text(support_skills=None), encoding="utf-8")
            self.assertEqual([], harness.load_config(root)["structure"].get("support_skills", []))

    def test_missing_skill_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            problems = self.problems(Path(temporary), ["example"])
            self.assertEqual(1, len(problems))
            self.assertIn("Skill がありません", problems[0])

    def test_frontmatter_is_checked(self) -> None:
        cases = (
            ("no frontmatter\n", "frontmatter がありません"),
            ("---\nname: example\n", "終了行"),
            ("---\nname: other\ndescription: x\n---\n", "ディレクトリ名と一致しません"),
            ("---\nname: example\n---\n", "description がありません"),
        )
        for head, message in cases:
            with self.subTest(message=message), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                self.write_skill(root, "example", frontmatter=head)
                problems = self.problems(root, ["example"])
                self.assertEqual(1, len(problems), problems)
                self.assertIn(message, problems[0])

    def test_skill_and_references_links_are_checked_without_role_validation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.write_skill(root, "example", body="[missing](missing.md)\n")
            reference = root / ".agents/skills/example/references/note.md"
            reference.parent.mkdir(parents=True)
            reference.write_text("[gone](gone.md)\n", encoding="utf-8")
            # 役割の検査（validate_agents など）は呼ばれない。
            with mock.patch.object(harness, "validate_agents", side_effect=AssertionError("role check")):
                problems = self.problems(root, ["example"])
            self.assertEqual(2, len(problems), problems)
            self.assertTrue(any("SKILL.md" in item for item in problems))
            self.assertTrue(any("references/note.md" in item for item in problems))

    def test_valid_support_skill_passes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.write_skill(root, "example", body="[self](SKILL.md)\n")
            self.assertEqual([], self.problems(root, ["example"]))

    def test_without_support_skills_key_nothing_changes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = {"structure": {"markdown_dirs": [], "required_files": [], "skills": []}}
            self.assertEqual([], harness.validate_structure(root, config))


class MemoryFolderIsNotValidatedTests(unittest.TestCase):
    """validate does not read the memory folder: broken records and stale generated files give no problems."""

    def test_broken_records_and_stale_generated_files_are_not_reported(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "AGENTS.md").write_text("# Instructions\n", encoding="utf-8")
            (root / ".repository-docs").mkdir()
            memory = root / ".harness/state/memory"
            folder = "2026-11-21-s-00000000-0000-4000-8000-000000000001"
            files = {
                # no state line, flat placement, id and file name differ, bad date, summary over 50 characters, broken link
                "long-term/m-wrong.md": "---\nschema_version: 2\nid: m-1\ncreated_at: 2026-13-40\nsummary: " + "あ" * 60 + "\n---\n# T\n\n[x](missing.md)\n",
                # flat session placement, missing keys, unknown kinds
                f"sessions/{folder}/summary.md": "---\nschema_version: 2\nid: s-1\n---\n",
                f"sessions/2026/11/{folder}/general/l-1.md": "---\nschema_version: 2\nid: l-1\nkinds: [unknown]\n---\n",
                # generated files that do not match the records
                "index.md": "# stale\n",
                "MEMORY.md": "# stale\n",
                "index/other.md": "# stale\n",
            }
            for relative, body in files.items():
                path = memory / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(body, encoding="utf-8")
            config = {"structure": {"markdown_dirs": [".repository-docs"], "required_files": ["AGENTS.md"], "skills": []}}
            self.assertEqual([], harness.validate_structure(root, config))


class AnchorTests(unittest.TestCase):
    def problems(self, files: dict[str, str], **structure) -> list[str]:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for relative, text in files.items():
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
            config = {"structure": {"markdown_dirs": [], "required_files": ["a.md"], "skills": [], **structure}}
            return harness.validate_structure(root, config)

    def test_matching_anchor_passes_and_mismatch_is_reported(self) -> None:
        target = "# T\n\n## 書込み抑制の範囲と限界\n\n## 手順（概要）\n\n## `code` と [link](x.md) text\n"
        ok = "[a](b.md#書込み抑制の範囲と限界) [b](b.md#手順概要) [c](b.md#code-と-link-text) [d](b.md#%E6%89%8B%E9%A0%86%E6%A6%82%E8%A6%81)\n"
        self.assertEqual([], self.problems({"a.md": ok, "b.md": target}))
        problems = self.problems({"a.md": "[a](b.md#ありません)\n", "b.md": target})
        self.assertEqual(1, len(problems))
        self.assertIn("参照先の見出しがありません: a.md → b.md#ありません", problems[0])

    def test_same_file_anchor(self) -> None:
        self.assertEqual([], self.problems({"a.md": "# Title Here\n[x](#title-here)\n"}))
        self.assertEqual(1, len(self.problems({"a.md": "# Title\n[x](#nothing)\n"})))

    def test_headings_in_code_fences_are_ignored(self) -> None:
        text = "# Real\n```bash\n# comment\n```\n~~~\n# tilde\n~~~\n"
        self.assertEqual([], self.problems({"a.md": text + "[x](#real)\n"}))
        self.assertEqual(1, len(self.problems({"a.md": text + "[x](#comment)\n"})))
        self.assertEqual(1, len(self.problems({"a.md": text + "[x](#tilde)\n"})))

    def test_links_in_code_fences_are_ignored(self) -> None:
        text = "# Real\n```md\n[x](missing.md#missing)\n````\n~~~md\n[x](#missing)\n~~~\n[x](#real)\n"
        self.assertEqual([], self.problems({"a.md": text}))
        self.assertEqual(1, len(self.problems({"a.md": text + "[x](missing.md)\n"})))

    def test_duplicate_headings_get_numeric_suffix(self) -> None:
        text = "# Dup\n# Dup\n# Dup\n[a](#dup) [b](#dup-1) [c](#dup-2)\n"
        self.assertEqual([], self.problems({"a.md": text}))
        self.assertEqual(1, len(self.problems({"a.md": text + "[d](#dup-3)\n"})))

    def test_uncertain_link_forms_are_skipped(self) -> None:
        text = '# T\n[a](b.md#x "title") [b](<b.md#x>) [c](b.txt#x) [d](https://e.com/#x)\n'
        self.assertEqual([], self.problems({"a.md": text, "b.md": "# B\n", "b.txt": "x"}))


class CheckRunnerTests(unittest.TestCase):
    def test_success_failure_and_timeout_keep_raw_logs(self) -> None:
        checks = {"timeout_seconds": 1, "max_output_chars": 100}
        cases = [
            ("success", "print('done')", True),
            ("failure", "raise SystemExit(7)", False),
            ("timeout", "import time; time.sleep(2)", False),
        ]
        run_dir = HARNESS / ".harness-results"
        run_dir.mkdir(exist_ok=True)
        names = {case: f"{case}-{uuid4().hex}" for case, _, _ in cases}
        log_paths = [run_dir / f"{name}.{stream}.log" for name in names.values() for stream in ("stdout", "stderr")]
        try:
            for name, script, expected in cases:
                log_name = names[name]
                command = {"name": log_name, "argv": ["{python}", "-c", script]}
                with self.subTest(name=name), contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(expected, harness.run_command(ROOT, command, checks, run_dir))
                self.assertTrue((run_dir / f"{log_name}.stdout.log").exists())
                self.assertTrue((run_dir / f"{log_name}.stderr.log").exists())
            self.assertIn("時間切れ", (run_dir / f"{names['timeout']}.stderr.log").read_text(encoding="utf-8"))
        finally:
            for path in log_paths:
                path.unlink(missing_ok=True)


class SearchTests(unittest.TestCase):
    CONFIG = {
        "include": ["*.md"],
        "exclude_dirs": [".git"],
        "max_files": 1,
        "max_file_bytes": 1000,
        "context_lines": 1,
        "max_output_chars": 100,
    }

    def test_search_is_bounded_and_show_is_local(self) -> None:
        root = HARNESS / "tests/fixtures/search"
        hits, limited = inspect_repo.search(root, self.CONFIG, "target")
        self.assertEqual([inspect_repo.SearchHit("a.md", 2, 1)], hits)
        self.assertTrue(limited)
        excerpt = inspect_repo.show(root, self.CONFIG, "a.md", 2)
        self.assertIn("1 | first", excerpt)
        self.assertIn("3 | third", excerpt)
        with self.assertRaises(harness.HarnessError):
            inspect_repo.show(root, self.CONFIG, "../outside.md", 1)

    def test_search_and_show_include_repository_and_project_docs(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for relative in (".repository-docs/operations/guide.md", "docs/project.md"):
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("needle-document\n", encoding="utf-8")
            config = {**self.CONFIG, "max_files": 10}
            hits, limited = inspect_repo.search(root, config, "needle-document")
            self.assertFalse(limited)
            self.assertEqual({".repository-docs/operations/guide.md", "docs/project.md"}, {hit.path for hit in hits})
            for relative in (".repository-docs/operations/guide.md", "docs/project.md"):
                with self.subTest(relative=relative):
                    self.assertIn("needle-document", inspect_repo.show(root, config, relative, 1))

    def test_display_limit(self) -> None:
        output = inspect_repo._bounded("x" * 200, 80)
        self.assertLessEqual(len(output), 80)
        self.assertIn("表示上限", output)

    def test_search_and_show_exclude_runtime_but_include_memory(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for relative in (
                ".harness/state/skills/runtime.md",
                ".harness/state/subagent-history/session.md",
                ".harness/state/memory/long-term/knowledge.md",
            ):
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("needle-template\n", encoding="utf-8")
            config = {**self.CONFIG, "exclude_paths": [".harness/state/skills", ".harness/state/subagent-history"]}
            hits, limited = inspect_repo.search(root, config, "needle-template")
            self.assertFalse(limited)
            self.assertEqual([inspect_repo.SearchHit(".harness/state/memory/long-term/knowledge.md", 1, 1)], hits)
            for relative in (".harness/state/skills/runtime.md", ".harness/state/subagent-history/session.md"):
                with self.subTest(relative=relative), self.assertRaisesRegex(harness.HarnessError, "除外"):
                    inspect_repo.show(root, config, relative, 1)
            self.assertIn("needle-template", inspect_repo.show(root, config, ".harness/state/memory/long-term/knowledge.md", 1))


    def test_cli_output_uses_terminal_encoding_safely(self) -> None:
        config = {"search": self.CONFIG}
        cases = [
            ("ascii", "show", "日本語", 0, "\\u65e5\\u672c\\u8a9e"),
            ("utf-8", "show", "日本語", 0, "日本語"),
            ("ascii", "search", None, 2, "\\u691c\\u7d22\\u30a8\\u30e9\\u30fc"),
        ]
        for encoding, action, result, expected_code, expected_text in cases:
            with self.subTest(encoding=encoding, action=action):
                output = io.BytesIO()
                error = io.BytesIO()
                stdout = io.TextIOWrapper(output, encoding=encoding)
                stderr = io.TextIOWrapper(error, encoding=encoding)
                argv = ["inspect_repo.py", action, "sample"]
                if action == "show":
                    argv.append("1")
                with (
                    mock.patch.object(sys, "argv", argv),
                    mock.patch.object(inspect_repo, "load_config", return_value=config),
                    mock.patch.object(inspect_repo, "show", return_value=result),
                    mock.patch.object(inspect_repo, "search", side_effect=harness.HarnessError("失敗")),
                    contextlib.redirect_stdout(stdout),
                    contextlib.redirect_stderr(stderr),
                ):
                    self.assertEqual(expected_code, inspect_repo.main())
                stdout.flush()
                stderr.flush()
                displayed = (output if expected_code == 0 else error).getvalue().decode(encoding)
                self.assertIn(expected_text, displayed)


if __name__ == "__main__":
    unittest.main()
