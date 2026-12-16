"""Per-environment structure checks: Codex, Claude and Antigravity definitions, launch procedures and shared content."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / ".harness" / "scripts"))
import harness  # noqa: E402


SKILL = "delegate-investigate"
SKILL_TEXT = (
    f"---\nname: {SKILL}\ndescription: 調べるときに使う。\n---\n\n"
    "起動手順は [codex](references/launch-codex.md)、[claude](references/launch-claude.md)、[antigravity](references/launch-antigravity.md) を読む。\n"
)
AGENT_TEXT = (
    "---\nname: investigate\ndescription: 調査担当。\nmodel: sonnet\neffort: medium\n"
    "disallowedTools: Write, Edit, NotebookEdit, Agent\n---\n\n"
    f"[{SKILL}](../../.agents/skills/{SKILL}/SKILL.md) を読む。\n"
)
ANTIGRAVITY_AGENT_TEXT = (
    "---\nname: investigate\ndescription: 調査担当。\n"
    "subagent: true\nmainAgent: false\n# 仮設定\nmodel: flash\n"
    "tools: [read_file, run_command, search_web]\n---\n\n"
    f"[{SKILL}](../skills/{SKILL}/SKILL.md) を読む。\n"
)
WRAPPER_TEXT = (
    f"---\nname: {SKILL}\ndescription: 調べるときに使う。\n---\n\n"
    f"手順の正本は [.agents/skills/{SKILL}/SKILL.md](../../../.agents/skills/{SKILL}/SKILL.md) です。"
    "最初にそれを Read し、その内容に従ってください。\n"
)
def _hook(event_command: str, shell: str | None = "bash") -> dict:
    item = {"type": "command", "command": event_command}
    if shell:
        item["shell"] = shell
    return {"hooks": [item]}


HOOK_COMMAND = 'root="$(git rev-parse --show-toplevel)" && uv run python "$root/.claude/hooks/subagent_history.py" {}'
COMPACT_COMMAND = HOOK_COMMAND.replace("subagent_history.py", "compact_plus.py")
GUARD_COMMAND = HOOK_COMMAND.replace("subagent_history.py", "pretool_guard.py").replace(" {}", "")
GUARD_SOURCE = 'READ_ONLY_ROLES = ("investigate",)\nWATCHED_TOOLS = ("Bash", "Write")\n'
SETTINGS = {
    "permissions": {"deny": ["Read(**/.env)"]},
    "hooks": {
        "PreToolUse": [{"matcher": "Bash|Write|PowerShell", "hooks": [{"type": "command", "command": GUARD_COMMAND, "shell": "bash", "timeout": 10}]}],
        "PreCompact": [_hook(COMPACT_COMMAND.format("pre-compact"))],
        "PostCompact": [_hook(COMPACT_COMMAND.format("post-compact"))],
        "SessionStart": [{"matcher": "compact", **_hook(COMPACT_COMMAND.format("session-start"))}],
        "SubagentStop": [{"matcher": "*", **_hook(HOOK_COMMAND.format("subagent-stop"))}],
        "UserPromptSubmit": [_hook(COMPACT_COMMAND.format("user-prompt-submit")),
                             _hook(HOOK_COMMAND.format("user-prompt-submit"))],
    },
}
MEMORY_COMMANDS = {
    "codex": (
        'root="$(git rev-parse --show-toplevel)" && "$root/.venv/bin/python" -X utf8 "$root/.codex/hooks/memory_context.py"',
        "$root = (git rev-parse --show-toplevel); if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }; if (-not (Test-Path -LiteralPath (Join-Path $root '.venv/Scripts/python.exe') -PathType Leaf)) { [Console]::Error.WriteLine('Missing project Python: .venv/Scripts/python.exe'); exit 1 }; & (Join-Path $root '.venv/Scripts/python.exe') -X utf8 (Join-Path $root '.codex/hooks/memory_context.py'); exit $LASTEXITCODE",
    ),
    "claude": (
        'root="${CLAUDE_PROJECT_DIR:-}"; if [ ! -f "$root/.claude/hooks/memory_context.py" ]; then root="$(git rev-parse --show-toplevel)" || exit; fi; "$root/.venv/$(case "$(uname -s)" in MINGW*|MSYS*|CYGWIN*) printf Scripts/python.exe;; *) printf bin/python;; esac)" -X utf8 "$root/.claude/hooks/memory_context.py"',
        None,
    ),
}
MEMORY_MATCHERS = {"SessionStart": "startup|resume|clear|compact|fork", "SubagentStart": "*", "UserPromptSubmit": None}
VENV_NOTICE_COMMANDS = {
    "codex": (
        'root="$(git rev-parse --show-toplevel)" && bash "$root/.harness/scripts/venv_notice.sh" codex {}',
        "$root = (git rev-parse --show-toplevel); & powershell -NoProfile -File (Join-Path $root '.harness/scripts/venv_notice.ps1') {}",
    ),
    "claude": ('root="${{CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}}" && bash "$root/.harness/scripts/venv_notice.sh" claude {}', None),
}
VENV_NOTICE_EVENTS = {"SessionStart": "session-start", "PreToolUse": "pre-tool-use"}
ANTIGRAVITY_HOOKS = {
    "pretool-guard": {
        "PreToolUse": [
            {
                "matcher": "|".join(harness.ANTIGRAVITY_GUARD_TOOLS),
                "hooks": [{"type": "command", "command": harness.ANTIGRAVITY_PRETOOL_COMMAND, "timeout": 10}],
            }
        ]
    },
    "memory-context": {
        event: [{"type": "command", "command": harness.ANTIGRAVITY_MEMORY_COMMAND, "timeout": 10}]
        for event in harness.ANTIGRAVITY_MEMORY_EVENTS
    },
    "venv-notice": {
        "SessionStart": [{"type": "command", "command": "bash ../.harness/scripts/venv_notice.sh antigravity session-start", "timeout": 5}]
    },
}
CONFIG_HEAD = """[search]
include = ["*.md"]
exclude_dirs = [".git"]
max_files = 1
max_file_bytes = 1
context_lines = 1
max_output_chars = 1

[structure]
markdown_dirs = []
required_files = ["AGENTS.md"]
skills = ["example"]
"""
CONFIG_TAIL = """
[checks]
timeout_seconds = 1
max_output_chars = 1
log_dir = "logs"

[[checks.commands]]
name = "unit"
argv = ["python"]
"""
CONFIG = {
    "structure": {
        "markdown_dirs": [],
        "required_files": [],
        "skills": [SKILL],
        "environments": ["codex", "claude", "antigravity"],
        "codex": {"required_files": [".codex/config.toml", ".harness/scripts/venv_notice.sh", ".harness/scripts/venv_notice.ps1"]},
        "claude": {
            "required_files": ["CLAUDE.md", ".claude/settings.json", ".harness/scripts/venv_notice.sh"],
            "read_only_roles": ["investigate"],
            "wrapper_skills": [SKILL],
        },
        "antigravity": {
            "required_files": ["GEMINI.md", ".agents/hooks.json", ".harness/scripts/venv_notice.sh"],
            "read_only_roles": ["investigate"],
        },
        "shared_content": {
            "files": [".agents/skills/delegate-*/SKILL.md"],
            "forbidden": ["fork_turns"],
        },
    }
}


def write(root: Path, relative: str, text: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def build_repository(root: Path) -> None:
    write(root, f".agents/skills/{SKILL}/SKILL.md", SKILL_TEXT)
    write(root, f".agents/skills/{SKILL}/references/launch-codex.md", "# codex\n")
    write(root, f".agents/skills/{SKILL}/references/launch-claude.md", "# claude\n")
    write(root, f".agents/skills/{SKILL}/references/launch-antigravity.md", "# antigravity\n")
    write(
        root,
        ".agents/skills/repository-memory/SKILL.md",
        "---\nname: repository-memory\ndescription: 経験知を扱う。\n---\n",
    )
    write(root, ".codex/config.toml", "")
    write(root, ".codex/hooks.json", json.dumps({"hooks": {}}))
    write(root, "CLAUDE.md", "@AGENTS.md\n")
    write(root, ".claude/agents/investigate.md", AGENT_TEXT)
    write(root, f".claude/skills/{SKILL}/SKILL.md", WRAPPER_TEXT)
    write(root, ".claude/settings.json", json.dumps(SETTINGS))
    write(root, ".claude/hooks/subagent_history.py", "")
    write(root, ".claude/hooks/compact_plus.py", "")
    write(root, ".claude/hooks/pretool_guard.py", GUARD_SOURCE)
    write(root, ".claude/hooks/guard_rules.json", '{"rules": []}')
    for environment in ("codex", "claude"):
        settings_path = f".{environment}/" + ("hooks.json" if environment == "codex" else "settings.json")
        settings = json.loads((root / settings_path).read_text(encoding="utf-8"))
        command, windows = MEMORY_COMMANDS[environment]
        item = {"type": "command", "command": command, "timeout": 10}
        if environment == "claude":
            item["shell"] = "bash"
        else:
            item.update({"commandWindows": windows, "additionalContextLimit": 0})
        for event, matcher in MEMORY_MATCHERS.items():
            group = {"hooks": [copy.deepcopy(item)]}
            if matcher:
                group = {"matcher": matcher, **group}
            settings["hooks"].setdefault(event, []).append(group)
        command, windows = VENV_NOTICE_COMMANDS[environment]
        for event, argument in VENV_NOTICE_EVENTS.items():
            notice = {"type": "command", "command": command.format(argument), "timeout": 5}
            if environment == "claude":
                notice["shell"] = "bash"
            else:
                notice["commandWindows"] = windows.format(argument)
            settings["hooks"].setdefault(event, []).append({"hooks": [notice]})
        write(root, settings_path, json.dumps(settings))
        write(root, f".{environment}/hooks/memory_context.py", "")
    write(root, "GEMINI.md", "# gemini\n")
    write(root, ".agents/agents/investigate.md", ANTIGRAVITY_AGENT_TEXT)
    write(root, ".agents/hooks.json", json.dumps(ANTIGRAVITY_HOOKS))
    write(root, ".agents/hooks/pretool_guard.py", "")
    write(root, ".agents/hooks/guard_rules.json", '{"rules": []}')
    write(root, ".agents/hooks/memory_context.py", "")
    write(root, ".harness/scripts/venv_notice.sh", "")
    write(root, ".harness/scripts/venv_notice.ps1", "")


class EnvironmentStructureTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.root = Path(self._temporary.name)
        build_repository(self.root)
        self.config = copy.deepcopy(CONFIG)
        patcher = mock.patch.object(harness, "validate_agents", return_value=[])
        patcher.start()
        self.addCleanup(patcher.stop)

    def problems(self, environments: list[str] | None = None) -> list[str]:
        return harness.validate_structure(self.root, self.config, environments)

    def assertProblem(self, text: str, environments: list[str] | None = None) -> None:
        problems = self.problems(environments)
        self.assertTrue(any(text in item for item in problems), problems)

    def test_complete_repository_passes_for_every_selection(self) -> None:
        for selection in (None, ["codex"], ["claude"], ["antigravity"]):
            with self.subTest(selection=selection):
                self.assertEqual([], self.problems(selection))

    def test_venv_notice_missing_reference_or_script_is_detected(self) -> None:
        for environment in ("codex", "claude"):
            settings_name = ".codex/hooks.json" if environment == "codex" else ".claude/settings.json"
            original = json.loads((self.root / settings_name).read_text(encoding="utf-8"))
            for event in VENV_NOTICE_EVENTS:
                with self.subTest(environment=environment, event=event):
                    settings = copy.deepcopy(original)
                    settings["hooks"][event] = [group for group in settings["hooks"][event]
                        if not any("venv_notice" in json.dumps(item) for item in group["hooks"])]
                    write(self.root, settings_name, json.dumps(settings))
                    self.assertProblem(f"{environment} venv_notice: missing {event} reference", [environment])
                    other = "claude" if environment == "codex" else "codex"
                    self.assertFalse(any("venv_notice:" in problem for problem in self.problems([other])))
            write(self.root, settings_name, json.dumps(original))
            self.assertEqual([], self.problems([environment]))
        settings = json.loads((self.root / ".codex/hooks.json").read_text(encoding="utf-8"))
        for group in settings["hooks"]["SessionStart"]:
            for item in group["hooks"]:
                if "venv_notice" in item.get("commandWindows", ""):
                    item["commandWindows"] = "echo venv_notice"
        write(self.root, ".codex/hooks.json", json.dumps(settings))
        self.assertProblem("codex venv_notice: SessionStart commandWindows must call venv_notice.ps1", ["codex"])
        for environment in ("codex", "claude", "antigravity"):
            with self.subTest(environment=environment, target="script"):
                build_repository(self.root)
                (self.root / ".harness/scripts/venv_notice.sh").unlink()
                self.assertProblem(".harness/scripts/venv_notice.sh", [environment])
        build_repository(self.root)
        (self.root / ".harness/scripts/venv_notice.ps1").unlink()
        self.assertProblem(".harness/scripts/venv_notice.ps1", ["codex"])

    def test_venv_notice_antigravity_registration_is_detected(self) -> None:
        build_repository(self.root)
        hooks = copy.deepcopy(ANTIGRAVITY_HOOKS)
        del hooks["venv-notice"]
        write(self.root, ".agents/hooks.json", json.dumps(hooks))
        self.assertProblem("antigravity venv_notice: missing venv-notice SessionStart registration", ["antigravity"])
        hooks["venv-notice"] = {"SessionStart": [{"type": "command", "command": "echo hi", "timeout": 5}]}
        write(self.root, ".agents/hooks.json", json.dumps(hooks))
        self.assertProblem("antigravity venv_notice: missing venv-notice SessionStart registration", ["antigravity"])

    def test_memory_context_missing_registrations_and_scope(self) -> None:
        for environment in ("codex", "claude"):
            settings_path = self.root / f".{environment}" / ("hooks.json" if environment == "codex" else "settings.json")
            original = json.loads(settings_path.read_text(encoding="utf-8"))
            for event in ("SessionStart", "SubagentStart", "UserPromptSubmit"):
                with self.subTest(environment=environment, event=event):
                    settings = copy.deepcopy(original)
                    settings["hooks"][event] = [group for group in settings["hooks"][event]
                        if not any("memory_context.py" in item.get("command", "") for item in group["hooks"])]
                    write(self.root, settings_path.relative_to(self.root).as_posix(), json.dumps(settings))
                    self.assertProblem(f"{environment} memory_context: missing {event} registration", [environment])
                    other = "claude" if environment == "codex" else "codex"
                    self.assertFalse(any("memory_context" in problem for problem in self.problems([other])))
            write(self.root, settings_path.relative_to(self.root).as_posix(), json.dumps(original))

    def test_memory_context_bad_matcher_command_and_missing_file(self) -> None:
        for environment in ("codex", "claude"):
            settings_path = self.root / f".{environment}" / ("hooks.json" if environment == "codex" else "settings.json")
            original = json.loads(settings_path.read_text(encoding="utf-8"))
            for event, key, value, expected in (
                ("SessionStart", "matcher", "compact", "matcher missing"),
                ("SubagentStart", "matcher", "review", "matcher must include all agents"),
                ("UserPromptSubmit", "command", "echo memory_context.py", "command must launch"),
            ):
                with self.subTest(environment=environment, event=event, key=key):
                    settings = copy.deepcopy(original)
                    group = next(g for g in settings["hooks"][event] if any("memory_context.py" in h.get("command", "") for h in g["hooks"]))
                    (group if key == "matcher" else group["hooks"][0])[key] = value
                    write(self.root, settings_path.relative_to(self.root).as_posix(), json.dumps(settings))
                    self.assertProblem(f"{environment} memory_context: {event} {expected}", [environment])
            write(self.root, settings_path.relative_to(self.root).as_posix(), json.dumps(original))
            (self.root / f".{environment}/hooks/memory_context.py").unlink()
            self.assertProblem(f"{environment} memory_context: missing .{environment}/hooks/memory_context.py", [environment])

    def test_memory_context_windows_command_and_context_limit(self) -> None:
        path = self.root / ".codex/hooks.json"
        original = json.loads(path.read_text(encoding="utf-8"))
        for key, value, expected in (
            ("commandWindows", "python wrong/memory_context.py", "commandWindows must launch"),
            ("additionalContextLimit", 2500, "additionalContextLimit must be 0"),
        ):
            settings = copy.deepcopy(original)
            group = next(g for g in settings["hooks"]["UserPromptSubmit"] if any("memory_context.py" in h.get("command", "") for h in g["hooks"]))
            group["hooks"][0][key] = value
            write(self.root, ".codex/hooks.json", json.dumps(settings))
            self.assertProblem(f"codex memory_context: UserPromptSubmit {expected}", ["codex"])

    def test_memory_context_nonexecuting_commands_are_rejected(self) -> None:
        for environment in ("codex", "claude"):
            relative = f".{environment}/" + ("hooks.json" if environment == "codex" else "settings.json")
            original = json.loads((self.root / relative).read_text(encoding="utf-8"))
            keys = ("command", "commandWindows") if environment == "codex" else ("command",)
            for event in ("SessionStart", "SubagentStart", "UserPromptSubmit"):
                for key in keys:
                    for prefix in ("# ", "exit 0; ", "echo "):
                        with self.subTest(environment=environment, event=event, key=key, prefix=prefix):
                            settings = copy.deepcopy(original)
                            group = next(g for g in settings["hooks"][event] if any("memory_context.py" in h.get("command", "") for h in g["hooks"]))
                            group["hooks"][0][key] = prefix + group["hooks"][0][key]
                            write(self.root, relative, json.dumps(settings))
                            self.assertProblem(f"{environment} memory_context: {event} {key} must launch", [environment])
            write(self.root, relative, json.dumps(original))

    def test_unknown_environment_is_a_configuration_error(self) -> None:
        with self.assertRaisesRegex(harness.HarnessError, "設定にない実行環境"):
            self.problems(["other"])

    def test_empty_skills_preserves_direct_config_environment_behavior(self) -> None:
        self.config["structure"]["skills"] = []
        (self.root / "CLAUDE.md").unlink()
        (self.root / f".claude/skills/{SKILL}/SKILL.md").unlink()
        self.assertEqual([], self.problems(["claude"]))

    def test_missing_environment_file_is_reported_only_for_that_environment(self) -> None:
        (self.root / "CLAUDE.md").unlink()
        self.assertProblem("CLAUDE.md", ["claude"])
        self.assertProblem("CLAUDE.md")
        self.assertEqual([], self.problems(["codex"]))

    def test_missing_launch_procedure_is_reported_for_the_selected_environment(self) -> None:
        (self.root / f".agents/skills/{SKILL}/references/launch-claude.md").unlink()
        self.assertProblem("起動手順がありません（claude）", ["claude"])
        self.assertFalse(any("起動手順がありません" in item for item in self.problems(["codex"])))

    def test_skill_must_point_to_every_configured_launch_procedure(self) -> None:
        write(self.root, f".agents/skills/{SKILL}/SKILL.md", SKILL_TEXT.replace("launch-claude.md", "other.md"))
        self.assertProblem("launch-claude.md を案内していません", ["codex"])

    def test_missing_claude_agent_is_reported(self) -> None:
        (self.root / ".claude/agents/investigate.md").unlink()
        self.assertProblem("役割定義がありません", ["claude"])

    def test_claude_agent_frontmatter_is_checked(self) -> None:
        write(self.root, ".claude/agents/investigate.md", AGENT_TEXT.replace("model: sonnet\n", ""))
        self.assertProblem("model がありません", ["claude"])
        write(self.root, ".claude/agents/investigate.md", AGENT_TEXT.replace("name: investigate", "name: other"))
        self.assertProblem("役割名がファイル名と一致しません", ["claude"])

    def test_read_only_role_must_deny_editing_tools(self) -> None:
        write(
            self.root,
            ".claude/agents/investigate.md",
            AGENT_TEXT.replace("disallowedTools: Write, Edit, NotebookEdit, Agent\n", "disallowedTools: Agent\n"),
        )
        self.assertProblem("Write と Edit が必要", ["claude"])

    def test_unknown_read_only_role_is_reported(self) -> None:
        self.config["structure"]["claude"]["read_only_roles"] = ["investgate"]
        self.assertProblem("未知の役割", ["claude"])

    def test_every_role_must_deny_further_delegation(self) -> None:
        write(
            self.root,
            ".claude/agents/investigate.md",
            AGENT_TEXT.replace("disallowedTools: Write, Edit, NotebookEdit, Agent\n", "disallowedTools: Write, Edit\n"),
        )
        self.assertProblem("disallowedTools に Agent が必要", ["claude"])

    def test_wrapper_description_mismatch_is_reported(self) -> None:
        write(self.root, f".claude/skills/{SKILL}/SKILL.md", WRAPPER_TEXT.replace("調べる", "探す"))
        self.assertProblem("description が正本と一致しません", ["claude"])
        self.assertEqual([], self.problems(["codex"]))

    def test_wrapper_name_mismatch_is_reported(self) -> None:
        write(self.root, f".claude/skills/{SKILL}/SKILL.md", WRAPPER_TEXT.replace(f"name: {SKILL}", "name: other"))
        self.assertProblem("name が正本と一致しません", ["claude"])

    def test_missing_wrapper_is_reported(self) -> None:
        (self.root / f".claude/skills/{SKILL}/SKILL.md").unlink()
        self.assertProblem("ラッパーがありません", ["claude"])

    def test_wrapper_required_and_diagnostics_are_deduplicated(self) -> None:
        path = f".claude/skills/{SKILL}/SKILL.md"
        self.config["structure"]["claude"]["required_files"].extend([path, path])
        (self.root / path).unlink()
        problems = self.problems(["claude"])
        self.assertEqual(1, sum("必要なファイルがありません（claude）" in p and path in p for p in problems))
        self.assertEqual(1, sum("ラッパーがありません" in p and path in p for p in problems))
        self.assertFalse(any(path in p for p in self.problems(["codex"])))

    def test_added_wrapper_is_checked_and_links_are_scanned_for_every_selection(self) -> None:
        name = "extra"
        path = f".claude/skills/{name}/SKILL.md"
        self.config["structure"]["claude"]["wrapper_skills"].append(name)
        source = f"---\nname: {name}\ndescription: Extra.\n---\n"
        write(self.root, f".agents/skills/{name}/SKILL.md", source)
        write(self.root, path, source + f"\n[正本](../../../.agents/skills/{name}/SKILL.md) [broken](missing.md)\n")
        for selection in (None, ["codex"], ["claude"], ["antigravity"]):
            with self.subTest(selection=selection):
                problems = self.problems(selection)
                self.assertEqual(1, sum("参照先がありません" in p and path in p for p in problems), problems)
        (self.root / path).unlink()
        self.assertProblem(f"必要なファイルがありません（claude）: {path}", ["claude"])
        self.assertProblem(f"ラッパーがありません: {path}", ["claude"])

    def test_old_and_new_toml_derive_same_wrapper_requirements(self) -> None:
        wrapper = f".claude/skills/{SKILL}/SKILL.md"
        new_style = f'environments = ["claude"]\n[structure.claude]\nwrapper_skills = ["{SKILL}"]\n'
        old_style = f'environments = ["claude"]\n[structure.claude]\nrequired_files = ["{wrapper}", "{wrapper}"]\nwrapper_skills = ["{SKILL}"]\n'
        for old, fragment in ((False, new_style), (True, old_style)):
            with self.subTest(old=old), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                write(root, str(harness.CONFIG), f"{CONFIG_HEAD}{fragment}{CONFIG_TAIL}")
                structure = harness.load_config(root)["structure"]
                self.assertEqual(1, harness._environment_required_files(structure, "claude").count(wrapper))

    def test_wrapper_without_source_is_reported(self) -> None:
        (self.root / f".agents/skills/{SKILL}/SKILL.md").unlink()
        self.assertProblem("ラッパーの正本がありません", ["claude"])

    def test_wrapper_without_link_is_reported(self) -> None:
        text = WRAPPER_TEXT.replace(f"../../../.agents/skills/{SKILL}/SKILL.md", "SKILL.md")
        write(self.root, f".claude/skills/{SKILL}/SKILL.md", text)
        self.assertProblem("正本へのリンク", ["claude"])

    def test_wrapper_copying_the_procedure_is_reported(self) -> None:
        write(self.root, f".claude/skills/{SKILL}/SKILL.md", WRAPPER_TEXT + "手順。" * 200)
        self.assertProblem("本文が長すぎます", ["claude"])

    def test_invalid_claude_settings_are_reported(self) -> None:
        write(self.root, ".claude/settings.json", "{broken")
        self.assertProblem("設定を読めません", ["claude"])
        write(self.root, ".claude/settings.json", '{"permissions": {"deny": "Read"}}')
        self.assertProblem("permissions.deny は文字列の配列", ["claude"])

    def write_settings(self, settings: dict) -> None:
        write(self.root, ".claude/settings.json", json.dumps(settings))

    def test_missing_hooks_are_reported(self) -> None:
        settings = copy.deepcopy(SETTINGS)
        del settings["hooks"]
        self.write_settings(settings)
        self.assertProblem("hooks がありません", ["claude"])
        settings = copy.deepcopy(SETTINGS)
        del settings["hooks"]["UserPromptSubmit"]
        self.write_settings(settings)
        self.assertProblem("UserPromptSubmit の履歴 Hook がありません", ["claude"])
        self.assertProblem("UserPromptSubmit のcompact-plus Hook がありません", ["claude"])
        self.assertEqual([], self.problems(["codex"]))

    def test_hook_without_explicit_bash_shell_is_reported(self) -> None:
        settings = copy.deepcopy(SETTINGS)
        del settings["hooks"]["SubagentStop"][0]["hooks"][0]["shell"]
        self.write_settings(settings)
        self.assertProblem('SubagentStop Hook に "shell": "bash" が必要', ["claude"])
        settings["hooks"]["SubagentStop"][0]["hooks"][0]["shell"] = "powershell"
        self.write_settings(settings)
        self.assertProblem('"shell": "bash" が必要', ["claude"])

    def test_missing_compact_plus_hooks_are_reported(self) -> None:
        for event in ("PreCompact", "PostCompact", "SessionStart"):
            with self.subTest(event=event):
                settings = copy.deepcopy(SETTINGS)
                del settings["hooks"][event]
                self.write_settings(settings)
                self.assertProblem(f"{event} のcompact-plus Hook がありません", ["claude"])
        settings = copy.deepcopy(SETTINGS)
        del settings["hooks"]["UserPromptSubmit"][0]
        self.write_settings(settings)
        self.assertProblem("UserPromptSubmit のcompact-plus Hook がありません", ["claude"])

    def test_compact_plus_hook_without_bash_or_matcher_is_reported(self) -> None:
        settings = copy.deepcopy(SETTINGS)
        del settings["hooks"]["PreCompact"][0]["hooks"][0]["shell"]
        self.write_settings(settings)
        self.assertProblem('PreCompact Hook に "shell": "bash" が必要', ["claude"])
        settings = copy.deepcopy(SETTINGS)
        settings["hooks"]["SessionStart"][0]["matcher"] = "startup"
        self.write_settings(settings)
        self.assertProblem('matcher "compact" が必要', ["claude"])

    def test_compact_plus_script_missing_is_reported(self) -> None:
        (self.root / ".claude/hooks/compact_plus.py").unlink()
        self.assertProblem("参照する実行ファイルがありません: .claude/hooks/compact_plus.py", ["claude"])

    def test_hook_referencing_missing_script_is_reported(self) -> None:
        (self.root / ".claude/hooks/subagent_history.py").unlink()
        self.assertProblem("参照する実行ファイルがありません", ["claude"])

    def test_hook_command_without_root_script_is_reported(self) -> None:
        settings = copy.deepcopy(SETTINGS)
        settings["hooks"]["SubagentStop"][0]["hooks"][0]["command"] = "python subagent_history.py subagent-stop"
        self.write_settings(settings)
        self.assertProblem("を参照していません", ["claude"])

    def test_pretool_guard_registration_is_checked(self) -> None:
        settings = copy.deepcopy(SETTINGS)
        del settings["hooks"]["PreToolUse"]
        self.write_settings(settings)
        self.assertProblem("PreToolUse の権限制御 Hook がありません", ["claude"])
        settings = copy.deepcopy(SETTINGS)
        del settings["hooks"]["PreToolUse"][0]["hooks"][0]["shell"]
        self.write_settings(settings)
        self.assertProblem('PreToolUse Hook に "shell": "bash" が必要', ["claude"])
        settings = copy.deepcopy(SETTINGS)
        settings["hooks"]["PreToolUse"][0]["matcher"] = "Bash"
        self.write_settings(settings)
        self.assertProblem("matcher に不足するツールがあります: Write", ["claude"])

    def test_pretool_guard_files_and_constants_are_checked(self) -> None:
        write(self.root, ".claude/hooks/pretool_guard.py", GUARD_SOURCE.replace('("investigate",)', '("investigate", "review")'))
        self.assertProblem("READ_ONLY_ROLES が harness.toml の read_only_roles と一致しません", ["claude"])
        write(self.root, ".claude/hooks/pretool_guard.py", "READ_ONLY_ROLES = ('investigate',)\n")
        self.assertProblem("WATCHED_TOOLS がありません", ["claude"])
        write(self.root, ".claude/hooks/pretool_guard.py", GUARD_SOURCE)
        write(self.root, ".claude/hooks/guard_rules.json", '{"rules": {}}')
        self.assertProblem("規則ファイルが不正です", ["claude"])
        (self.root / ".claude/hooks/guard_rules.json").unlink()
        self.assertProblem("規則ファイルがありません", ["claude"])
        (self.root / ".claude/hooks/pretool_guard.py").unlink()
        self.assertProblem("参照する実行ファイルがありません: .claude/hooks/pretool_guard.py", ["claude"])

    def test_environment_specific_terms_in_shared_files_are_reported(self) -> None:
        write(self.root, f".agents/skills/{SKILL}/SKILL.md", SKILL_TEXT + '`fork_turns="none"` を指定する。\n')
        self.assertProblem("SKILL.md:7: fork_turns")
        launch = self.root / f".agents/skills/{SKILL}/references/launch-codex.md"
        launch.write_text('`fork_turns="none"` を指定する。\n', encoding="utf-8")
        self.assertEqual(1, len(self.problems()))

    def test_shared_content_pattern_without_files_is_reported(self) -> None:
        self.config["structure"]["shared_content"]["files"] = ["missing/*.md"]
        self.assertProblem("検査対象がありません")

    def test_invalid_environment_configuration_is_rejected(self) -> None:
        for fragment in (
            'environments = ["Bad Name"]',
            'environments = ["claude"]\n[structure.claude]\nrequired_files = ["../outside"]',
            'environments = ["claude"]\n[structure.shared_content]\nfiles = ["../x.md"]\nforbidden = ["a"]',
            'environments = ["claude"]\n[structure.shared_content]\nfiles = ["x.md"]',
            'environments = ["claude"]\n[structure.claude]\nwrapper_skills = ["Bad Name"]',
        ):
            with self.subTest(fragment=fragment), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                config_path = root / harness.CONFIG
                config_path.parent.mkdir(parents=True)
                config_path.write_text(f"{CONFIG_HEAD}{fragment}\n{CONFIG_TAIL}", encoding="utf-8")
                with self.assertRaises(harness.HarnessError):
                    harness.load_config(root)


    def test_claude_guard_registration(self) -> None:
        path = ".claude/settings.json"
        for change in ("missing", "duplicate", "async", "rewake", "timeout", "type", "command", "matcher"):
            data = copy.deepcopy(SETTINGS)
            groups = data["hooks"]["PreToolUse"]
            item = groups[0]["hooks"][0]
            if change == "missing": data["hooks"]["PreToolUse"] = []
            elif change == "duplicate": data["hooks"]["PreToolUse"] = groups * 2
            elif change == "async": item["async"] = True
            elif change == "rewake": item["asyncRewake"] = True
            elif change == "timeout": item["timeout"] = 11
            elif change == "type": item["type"] = "prompt"
            elif change == "command": item["command"] = "python other.py"
            else: groups[0]["matcher"] = "Bash"
            with self.subTest(change=change):
                write(self.root, path, json.dumps(data))
                self.assertTrue(self.problems(["claude"]))

    def test_claude_guard_rule_entries(self) -> None:
        for rules in ({}, [None], [{"pattern": [], "decision": "prompt"}], [{"pattern": ["git"], "decision": "allow"}], [{"pattern": [1], "decision": "prompt"}]):
            with self.subTest(rules=rules):
                write(self.root, ".claude/hooks/guard_rules.json", json.dumps({"rules": rules}))
                self.assertProblem(".claude/hooks/guard_rules.json", ["claude"])

    def write_antigravity_hooks(self, data: dict) -> None:
        write(self.root, ".agents/hooks.json", json.dumps(data))

    def test_antigravity_missing_files_and_launch_procedure_scope(self) -> None:
        (self.root / "GEMINI.md").unlink()
        self.assertProblem("GEMINI.md", ["antigravity"])
        self.assertProblem("GEMINI.md")
        self.assertEqual([], self.problems(["codex"]))
        self.assertEqual([], self.problems(["claude"]))
        write(self.root, "GEMINI.md", "# gemini\n")

        launch = self.root / f".agents/skills/{SKILL}/references/launch-antigravity.md"
        launch.unlink()
        self.assertProblem("起動手順がありません（antigravity）", ["antigravity"])
        for other in (["codex"], ["claude"]):
            self.assertFalse(any("起動手順がありません" in item for item in self.problems(other)))
        write(self.root, f".agents/skills/{SKILL}/references/launch-antigravity.md", "# antigravity\n")

        write(self.root, f".agents/skills/{SKILL}/SKILL.md", SKILL_TEXT.replace("launch-antigravity.md", "other.md"))
        self.assertProblem("launch-antigravity.md を案内していません", ["codex"])
        write(self.root, f".agents/skills/{SKILL}/SKILL.md", SKILL_TEXT)

        (self.root / ".agents/agents/investigate.md").unlink()
        self.assertProblem("Antigravity の役割定義がありません", ["antigravity"])
        for other in (["codex"], ["claude"]):
            self.assertEqual([], self.problems(other))

    def test_antigravity_agent_frontmatter_and_skill_link(self) -> None:
        cases = (
            ("no frontmatter\n", "frontmatter がありません"),
            (ANTIGRAVITY_AGENT_TEXT.replace("model: flash\n", ""), "Antigravity の役割 investigate の model がありません"),
            (ANTIGRAVITY_AGENT_TEXT.replace("description: 調査担当。\n", ""), "Antigravity の役割 investigate の description がありません"),
            (ANTIGRAVITY_AGENT_TEXT.replace("name: investigate", "name: other"), "Antigravity の役割名がファイル名と一致しません"),
            (ANTIGRAVITY_AGENT_TEXT.replace("subagent: true\n", ""), "subagent: true が必要です"),
            (ANTIGRAVITY_AGENT_TEXT.replace("mainAgent: false\n", "mainAgent: true\n"), "mainAgent: false が必要です"),
            (ANTIGRAVITY_AGENT_TEXT.replace(f"[{SKILL}](../skills/{SKILL}/SKILL.md)", "手順"), f"共通 Skill（../skills/{SKILL}/SKILL.md）を案内していません"),
        )
        for text, expected in cases:
            with self.subTest(expected=expected):
                write(self.root, ".agents/agents/investigate.md", text)
                self.assertProblem(expected, ["antigravity"])
                self.assertEqual([], self.problems(["codex"]))
                self.assertEqual([], self.problems(["claude"]))
        write(self.root, ".agents/agents/investigate.md", ANTIGRAVITY_AGENT_TEXT)
        self.config["structure"]["antigravity"]["read_only_roles"] = ["investgate"]
        self.assertProblem("Antigravity の read_only_roles に未知の役割があります", ["antigravity"])

    def test_antigravity_role_tools_and_read_only_restrictions(self) -> None:
        for bad_tools in ("[]", "['read_file\"]", '"read_file"'):
            with self.subTest(bad_tools=bad_tools):
                write(
                    self.root,
                    ".agents/agents/investigate.md",
                    ANTIGRAVITY_AGENT_TEXT.replace("[read_file, run_command, search_web]", bad_tools),
                )
                self.assertProblem("tools が不正または空です", ["antigravity"])

        for editing_tool in ("edit_file", "write_file"):
            with self.subTest(editing_tool=editing_tool):
                write(
                    self.root,
                    ".agents/agents/investigate.md",
                    ANTIGRAVITY_AGENT_TEXT.replace("[read_file, run_command, search_web]", f"[read_file, {editing_tool}]"),
                )
                self.assertProblem(f"読み取り専用の役割 investigate は tools に {editing_tool} を含められません", ["antigravity"])

        for read_only in (["investigate"], []):
            with self.subTest(read_only=read_only):
                self.config["structure"]["antigravity"]["read_only_roles"] = read_only
                write(
                    self.root,
                    ".agents/agents/investigate.md",
                    ANTIGRAVITY_AGENT_TEXT.replace("[read_file, run_command, search_web]", "[read_file, invoke_subagent]"),
                )
                self.assertProblem("tools に invoke_subagent を含められません", ["antigravity"])

    def test_antigravity_hooks_nocache_and_registrations(self) -> None:
        bad_pretool_commands = (
            harness.ANTIGRAVITY_PRETOOL_COMMAND.replace(" --no-cache", ""),
            harness.ANTIGRAVITY_PRETOOL_COMMAND.replace("--no-cache", "--cache-dir ../uv.cache"),
            "# " + harness.ANTIGRAVITY_PRETOOL_COMMAND,
            "echo " + harness.ANTIGRAVITY_PRETOOL_COMMAND,
            "exit 0; " + harness.ANTIGRAVITY_PRETOOL_COMMAND,
        )
        for command in bad_pretool_commands:
            with self.subTest(pretool_command=command):
                hooks = copy.deepcopy(ANTIGRAVITY_HOOKS)
                hooks["pretool-guard"]["PreToolUse"][0]["hooks"][0]["command"] = command
                self.write_antigravity_hooks(hooks)
                self.assertProblem("command must launch hooks/pretool_guard.py with --no-cache", ["antigravity"])

        for change, expected in (
            ("timeout", "expected command with timeout 10"),
            ("type", "expected command with timeout 10"),
            ("matcher", "PreToolUse matcher missing edit_file, run_command, write_file"),
        ):
            with self.subTest(pretool_change=change):
                hooks = copy.deepcopy(ANTIGRAVITY_HOOKS)
                group = hooks["pretool-guard"]["PreToolUse"][0]
                if change == "timeout":
                    group["hooks"][0]["timeout"] = 11
                elif change == "type":
                    group["hooks"][0]["type"] = "prompt"
                else:
                    group["matcher"] = "read_file"
                self.write_antigravity_hooks(hooks)
                self.assertProblem(expected, ["antigravity"])

        bad_memory_commands = (
            harness.ANTIGRAVITY_MEMORY_COMMAND.replace(" --no-cache", ""),
            harness.ANTIGRAVITY_MEMORY_COMMAND.replace("--no-cache", "--cache-dir ../uv.cache"),
            "# " + harness.ANTIGRAVITY_MEMORY_COMMAND,
            "echo " + harness.ANTIGRAVITY_MEMORY_COMMAND,
            "exit 0; " + harness.ANTIGRAVITY_MEMORY_COMMAND,
        )
        for event in harness.ANTIGRAVITY_MEMORY_EVENTS:
            for command in bad_memory_commands:
                with self.subTest(event=event, memory_command=command):
                    hooks = copy.deepcopy(ANTIGRAVITY_HOOKS)
                    hooks["memory-context"][event][0]["command"] = command
                    self.write_antigravity_hooks(hooks)
                    self.assertProblem(f"antigravity memory_context: {event} command must launch .agents/hooks/memory_context.py", ["antigravity"])

            with self.subTest(missing_event=event):
                hooks = copy.deepcopy(ANTIGRAVITY_HOOKS)
                del hooks["memory-context"][event]
                self.write_antigravity_hooks(hooks)
                self.assertProblem(f"antigravity memory_context: missing {event} registration", ["antigravity"])
                for other in (["codex"], ["claude"]):
                    self.assertFalse(any("memory_context" in item for item in self.problems(other)))

    def test_antigravity_pretool_guard_structure_and_rules(self) -> None:
        write(self.root, ".agents/hooks.json", "{broken")
        self.assertProblem("Antigravity の設定を読めません", ["antigravity"])
        self.assertProblem("antigravity memory_context: invalid hook settings", ["antigravity"])

        hooks = copy.deepcopy(ANTIGRAVITY_HOOKS)
        del hooks["pretool-guard"]
        self.write_antigravity_hooks(hooks)
        self.assertProblem("Antigravity の設定に pretool-guard がありません", ["antigravity"])

        hooks = copy.deepcopy(ANTIGRAVITY_HOOKS)
        hooks["pretool-guard"]["PreToolUse"] = []
        self.write_antigravity_hooks(hooks)
        self.assertProblem("Antigravity の設定に PreToolUse の権限制御 Hook がありません", ["antigravity"])

        hooks = copy.deepcopy(ANTIGRAVITY_HOOKS)
        hooks["pretool-guard"]["PreToolUse"] = hooks["pretool-guard"]["PreToolUse"] * 2
        self.write_antigravity_hooks(hooks)
        self.assertProblem("Antigravity pretool guard: expected one PreToolUse guard registration", ["antigravity"])

        self.write_antigravity_hooks(ANTIGRAVITY_HOOKS)
        for rules in ({}, [None], [{"pattern": [], "decision": "prompt"}], [{"pattern": ["git"], "decision": "allow"}], [{"pattern": [1], "decision": "prompt"}]):
            with self.subTest(rules=rules):
                write(self.root, ".agents/hooks/guard_rules.json", json.dumps({"rules": rules}))
                self.assertProblem("Antigravity の PreToolUse Hook の規則ファイルが不正です: .agents/hooks/guard_rules.json", ["antigravity"])

        (self.root / ".agents/hooks/guard_rules.json").unlink()
        self.assertProblem("Antigravity の PreToolUse Hook の規則ファイルがありません: .agents/hooks/guard_rules.json", ["antigravity"])

        (self.root / ".agents/hooks/pretool_guard.py").unlink()
        self.assertProblem("Antigravity の PreToolUse Hook が参照する実行ファイルがありません: .agents/hooks/pretool_guard.py", ["antigravity"])

    def test_antigravity_memory_context_details(self) -> None:
        hooks = copy.deepcopy(ANTIGRAVITY_HOOKS)
        del hooks["memory-context"]
        self.write_antigravity_hooks(hooks)
        self.assertProblem("antigravity memory_context: invalid hook settings", ["antigravity"])

        for event in harness.ANTIGRAVITY_MEMORY_EVENTS:
            for key, value, expected in (
                ("timeout", 11, "timeout must be 10"),
                ("timeout", True, "timeout must be 10"),
                ("type", "prompt", "must be a command"),
            ):
                with self.subTest(event=event, key=key, value=value):
                    hooks = copy.deepcopy(ANTIGRAVITY_HOOKS)
                    hooks["memory-context"][event][0][key] = value
                    self.write_antigravity_hooks(hooks)
                    self.assertProblem(f"antigravity memory_context: {event} {expected}", ["antigravity"])

        self.write_antigravity_hooks(ANTIGRAVITY_HOOKS)
        (self.root / ".agents/hooks/memory_context.py").unlink()
        self.assertProblem("antigravity memory_context: missing .agents/hooks/memory_context.py", ["antigravity"])

    def test_antigravity_local_config_subset_and_protection(self) -> None:
        base_toml = (
            f'{CONFIG_HEAD}environments = ["codex", "claude", "antigravity"]\n'
            '[structure.antigravity]\n'
            'required_files = ["GEMINI.md", ".agents/hooks.json"]\n'
            'read_only_roles = ["investigate"]\n'
            f'{CONFIG_TAIL}'
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write(root, str(harness.CONFIG), base_toml)
            write(
                root,
                str(harness.LOCAL_CONFIG),
                '[structure]\nenvironments = ["antigravity"]\n'
                '[structure.antigravity]\nrequired_files = ["local-extra.md"]\n',
            )
            merged = harness.load_config(root)
            self.assertEqual(["antigravity"], merged["structure"]["environments"])
            self.assertEqual(
                ["GEMINI.md", ".agents/hooks.json", "local-extra.md"],
                merged["structure"]["antigravity"]["required_files"],
            )

            write(
                root,
                str(harness.LOCAL_CONFIG),
                '[structure.antigravity]\nread_only_roles = ["investigate"]\n',
            )
            with self.assertRaisesRegex(harness.HarnessError, r"structure\.antigravity\.read_only_roles"):
                harness.load_config(root)

if __name__ == "__main__":
    unittest.main()
