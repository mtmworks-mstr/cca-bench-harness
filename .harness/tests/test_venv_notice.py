"""Behavior and registration tests for the .venv-missing notice hooks (venv_notice.sh / venv_notice.ps1)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / ".harness/scripts"
NT = os.name == "nt"
WRAPPER_NOTE = "WindowsApps"

SH_COMBOS = (
    ("claude", "session-start"),
    ("claude", "pre-tool-use"),
    ("codex", "session-start"),
    ("codex", "pre-tool-use"),
    ("antigravity", "session-start"),
)
EVENT_NAMES = {"session-start": "SessionStart", "pre-tool-use": "PreToolUse"}
PS_EVENTS = ("session-start", "pre-tool-use")
CLAUDE_MATCHER = "Bash|PowerShell|Write|Edit|MultiEdit"
PS_COMMAND = "$root = (git rev-parse --show-toplevel); & powershell -NoProfile -File (Join-Path $root '.harness/scripts/venv_notice.ps1') {}"
CLAUDE_COMMAND = 'root="${{CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}}" && bash "$root/.harness/scripts/venv_notice.sh" claude {}'
CODEX_COMMAND = 'root="$(git rev-parse --show-toplevel)" && bash "$root/.harness/scripts/venv_notice.sh" codex {}'


def find_bash() -> str | None:
    if NT:
        for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramW6432"), os.environ.get("ProgramFiles(x86)")):
            if base and (Path(base) / "Git/bin/bash.exe").is_file():
                return str(Path(base) / "Git/bin/bash.exe")
        found = shutil.which("bash")
        return found if found and WRAPPER_NOTE not in found else None
    return shutil.which("bash")


BASH = find_bash()
POWERSHELL = shutil.which("powershell") if NT else None


def clean_environment(path_dir: Path) -> dict[str, str]:
    """An environment whose PATH holds only path_dir, so that uv presence is controlled by the test."""
    env = {"PATH": str(path_dir)}
    for key in ("SYSTEMROOT", "SystemRoot", "TEMP", "TMP", "TMPDIR", "WINDIR", "PATHEXT", "HOME", "USERPROFILE"):
        if key in os.environ:
            env[key] = os.environ[key]
    return env


class NoticeCase(unittest.TestCase):
    def make_root(self, name: str = "repo", with_ps1: bool = True) -> Path:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve() / name
        scripts = root / ".harness/scripts"
        scripts.mkdir(parents=True)
        shutil.copyfile(SCRIPTS / "venv_notice.sh", scripts / "venv_notice.sh")
        if with_ps1:
            shutil.copyfile(SCRIPTS / "venv_notice.ps1", scripts / "venv_notice.ps1")
        self.path_dir = Path(temporary.name).resolve() / "emptybin"
        self.path_dir.mkdir()
        return root

    def put_uv(self) -> None:
        dummy = self.path_dir / ("uv.exe" if NT else "uv")
        dummy.write_bytes(b"")
        dummy.chmod(0o755)

    @staticmethod
    def put_python(root: Path, layout: str) -> None:
        relative = {"posix": ".venv/bin/python", "windows": ".venv/Scripts/python.exe"}[layout]
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"")

    def run_sh(self, root: Path, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([BASH, str(root / ".harness/scripts/venv_notice.sh"), *args],
                              capture_output=True, env=clean_environment(self.path_dir), timeout=60)

    def run_ps1(self, root: Path, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([POWERSHELL, "-NoProfile", "-File", str(root / ".harness/scripts/venv_notice.ps1"), *args],
                              capture_output=True, env=clean_environment(self.path_dir), timeout=60)

    def check_notice(self, result: subprocess.CompletedProcess, root: Path, agent: str, event: str, uv: bool) -> dict:
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        self.assertEqual(result.stderr, b"")
        text = result.stdout.decode("ascii")
        output = json.loads(text)
        self.assertTrue(text.isascii())
        if agent == "antigravity":
            self.assertEqual(set(output), {"injectSteps"})
            step, = output["injectSteps"]
            self.assertEqual(set(step), {"systemMessage"})
            self.assertEqual(set(step["systemMessage"]), {"systemMessage"})
            model = step["systemMessage"]["systemMessage"]
            user = None
        else:
            self.assertEqual(set(output), {"systemMessage", "hookSpecificOutput"})
            inner = output["hookSpecificOutput"]
            self.assertEqual(set(inner), {"hookEventName", "additionalContext"})
            self.assertEqual(inner["hookEventName"], EVENT_NAMES[event])
            self.assertNotIn("permissionDecision", inner)
            user = output["systemMessage"]
            model = inner["additionalContext"]
            self.assertTrue(model.startswith(user))
        for message in (user, model):
            if message is None:
                continue
            self.assertIn("sync", message)
            if uv:
                self.assertNotIn("インストール", message)
            else:
                self.assertIn("uv", message)
                self.assertIn("インストール", message)
        self.assertIn("許可を得てから", model)
        self.assertIn("親に報告", model)
        expected = root.resolve().as_posix()
        if expected.isascii():
            self.assertIn(f"{expected} で uv --cache-dir {expected}/uv.cache sync".lower(), model.lower())
            self.assertNotIn("/c/", model.lower().replace(expected.lower(), ""))
        else:
            self.assertIn("リポジトリのルート", model)
            self.assertNotIn(":/", model)
        return output


@unittest.skipIf(BASH is None, "bash required")
class ShellScriptTests(NoticeCase):
    def test_state_a_prints_nothing(self):
        for layouts in (("posix",), ("windows",), ("posix", "windows")):
            for agent, event in SH_COMBOS:
                with self.subTest(layouts=layouts, agent=agent, event=event):
                    root = self.make_root()
                    for layout in layouts:
                        self.put_python(root, layout)
                    result = self.run_sh(root, agent, event)
                    self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b"", b""))

    def test_state_a_ignores_uv_presence(self):
        root = self.make_root()
        self.put_python(root, "posix")
        result = self.run_sh(root, "claude", "session-start")
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b"", b""))

    def test_state_b_and_c_for_every_agent_and_event(self):
        for agent, event in SH_COMBOS:
            for uv in (True, False):
                with self.subTest(agent=agent, event=event, uv=uv):
                    root = self.make_root()
                    if uv:
                        self.put_uv()
                    self.check_notice(self.run_sh(root, agent, event), root, agent, event, uv)

    def test_b_and_c_are_distinguishable(self):
        root = self.make_root()
        without = self.run_sh(root, "codex", "session-start").stdout
        self.put_uv()
        with_uv = self.run_sh(root, "codex", "session-start").stdout
        self.assertNotEqual(without, with_uv)

    def test_state_b_names_the_cache_directory_command(self):
        root = self.make_root()
        self.put_uv()
        output = json.loads(self.run_sh(root, "claude", "session-start").stdout)
        base = root.as_posix()
        self.assertIn(f"uv --cache-dir {base}/uv.cache sync".lower(), output["systemMessage"].lower())

    def test_empty_venv_directory_is_still_missing(self):
        root = self.make_root()
        (root / ".venv").mkdir()
        self.check_notice(self.run_sh(root, "claude", "session-start"), root, "claude", "session-start", False)

    def test_non_ascii_root_omits_the_path(self):
        root = self.make_root("検証 repo")
        self.put_uv()
        for agent, event in (("claude", "session-start"), ("antigravity", "session-start")):
            with self.subTest(agent=agent):
                self.check_notice(self.run_sh(root, agent, event), root, agent, event, True)
        root_c = self.make_root("検証")
        self.check_notice(self.run_sh(root_c, "codex", "pre-tool-use"), root_c, "codex", "pre-tool-use", False)

    def test_root_with_space_and_quote_stays_valid_json(self):
        root = self.make_root("with space")
        self.put_uv()
        self.check_notice(self.run_sh(root, "claude", "session-start"), root, "claude", "session-start", True)

    def test_unknown_arguments_fail_with_a_reason(self):
        root = self.make_root()
        for args in ((), ("claude",), ("claude", "stop"), ("other", "session-start"),
                     ("antigravity", "pre-tool-use"), ("claude", "session-start", "extra")):
            for python_present in (False, True):
                with self.subTest(args=args, python_present=python_present):
                    if python_present:
                        self.put_python(root, "posix")
                    result = self.run_sh(root, *args)
                    self.assertEqual(result.returncode, 1)
                    self.assertEqual(result.stdout, b"")
                    self.assertIn(b"unsupported arguments", result.stderr)

    @unittest.skipUnless(NT, "Windows path form")
    def test_windows_path_uses_drive_form(self):
        root = self.make_root()
        self.put_uv()
        output = json.loads(self.run_sh(root, "claude", "session-start").stdout)
        self.assertRegex(output["systemMessage"], r"[A-Za-z]:/")
        self.assertNotRegex(output["systemMessage"], r"(?<![A-Za-z0-9])/[a-z]/")


@unittest.skipUnless(POWERSHELL, "Windows powershell required")
class PowerShellScriptTests(NoticeCase):
    def test_state_a_prints_nothing(self):
        for layouts in (("posix",), ("windows",), ("posix", "windows")):
            for event in PS_EVENTS:
                with self.subTest(layouts=layouts, event=event):
                    root = self.make_root()
                    for layout in layouts:
                        self.put_python(root, layout)
                    result = self.run_ps1(root, event)
                    self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b"", b""))

    def test_state_b_and_c(self):
        for event in PS_EVENTS:
            for uv in (True, False):
                with self.subTest(event=event, uv=uv):
                    root = self.make_root()
                    if uv:
                        self.put_uv()
                    self.check_notice(self.run_ps1(root, event), root, "codex", event, uv)

    def test_output_matches_the_shell_script(self):
        if BASH is None:
            self.skipTest("bash required")
        root = self.make_root()
        self.put_uv()
        for event in PS_EVENTS:
            with self.subTest(event=event):
                self.assertEqual(json.loads(self.run_ps1(root, event).stdout), json.loads(self.run_sh(root, "codex", event).stdout))

    def test_non_ascii_root_omits_the_path(self):
        root = self.make_root("検証 repo")
        self.check_notice(self.run_ps1(root, "session-start"), root, "codex", "session-start", False)

    def test_unknown_arguments_fail_with_a_reason(self):
        root = self.make_root()
        for args in ((), ("stop",), ("session-start", "extra")):
            with self.subTest(args=args):
                result = self.run_ps1(root, *args)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, b"")
                self.assertIn(b"unsupported arguments", result.stderr)


class ScriptFileTests(unittest.TestCase):
    def test_scripts_have_no_carriage_return(self):
        # PowerShell scripts are excluded: .gitattributes specifies *.ps1 text eol=crlf.
        for name in ("venv_notice.sh",):
            with self.subTest(name=name):
                self.assertNotIn(b"\r", (SCRIPTS / name).read_bytes())

    def test_scripts_use_no_external_command_or_uv_sync(self):
        source = (SCRIPTS / "venv_notice.sh").read_text(encoding="utf-8")
        for line in source.splitlines():
            code = line.split("#", 1)[0] if not line.lstrip().startswith(("B_HEAD", "C_HEAD", "SUFFIX", "NOPATH", "PATH_")) else ""
            self.assertNotRegex(code, r"\b(git|uname|sed|awk|dirname|uv sync)\b", line)
        self.assertNotIn("exit 2", source)


class RegistrationTests(unittest.TestCase):
    @staticmethod
    def load(path: str) -> dict:
        return json.loads((ROOT / path).read_text(encoding="utf-8-sig"))

    def test_claude_groups_are_last_entries(self):
        hooks = self.load(".claude/settings.json")["hooks"]
        expectations = {
            "SessionStart": ("startup|resume|clear|fork", "session-start"),
            "PreToolUse": (CLAUDE_MATCHER, "pre-tool-use"),
        }
        for event, (matcher, argument) in expectations.items():
            with self.subTest(event=event):
                group = hooks[event][-1]
                self.assertEqual(group["matcher"], matcher)
                item, = group["hooks"]
                self.assertEqual(item, {"type": "command", "shell": "bash", "command": CLAUDE_COMMAND.format(argument), "timeout": 5})
                self.assertNotIn(" if ", item["command"])
                self.assertEqual(sum("venv_notice" in json.dumps(g) for g in hooks[event]), 1)

    def test_codex_groups_are_last_entries(self):
        hooks = self.load(".codex/hooks.json")["hooks"]
        expectations = {
            "SessionStart": ("startup|resume|clear|fork", "session-start"),
            "PreToolUse": ("Bash", "pre-tool-use"),
        }
        for event, (matcher, argument) in expectations.items():
            with self.subTest(event=event):
                group = hooks[event][-1]
                self.assertEqual(group["matcher"], matcher)
                item, = group["hooks"]
                self.assertEqual(item["type"], "command")
                self.assertEqual(item["timeout"], 5)
                self.assertEqual(item["command"], CODEX_COMMAND.format(argument))
                self.assertEqual(item["commandWindows"], PS_COMMAND.format(argument))
                for key in ("command", "commandWindows"):
                    self.assertNotIn("if (", item[key])
                    self.assertNotIn(" if ", item[key])
                self.assertEqual(sum("venv_notice" in json.dumps(g) for g in hooks[event]), 1)

    def test_antigravity_key_is_separate_and_session_start_only(self):
        data = self.load(".agents/hooks.json")
        self.assertEqual(list(data), ["pretool-guard", "memory-context", "log-cleanup", "venv-notice"])
        self.assertEqual(data["venv-notice"], {"SessionStart": [{
            "type": "command",
            "command": "bash ../.harness/scripts/venv_notice.sh antigravity session-start",
            "timeout": 5,
        }]})
        self.assertNotIn("PreToolUse", data["venv-notice"])


@unittest.skipUnless(POWERSHELL and shutil.which("git"), "Windows powershell and git required")
class CodexWindowsCommandTests(NoticeCase):
    def test_command_windows_runs_in_a_spaced_git_root(self):
        root = self.make_root("spaced repo name")
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        nested = root / "nested"
        nested.mkdir()
        hooks = json.loads((ROOT / ".codex/hooks.json").read_text(encoding="utf-8"))["hooks"]
        for event, argument in (("SessionStart", "session-start"), ("PreToolUse", "pre-tool-use")):
            command = hooks[event][-1]["hooks"][0]["commandWindows"]
            with self.subTest(event=event):
                result = subprocess.run([POWERSHELL, "-NoProfile", "-Command", command], cwd=nested,
                                        capture_output=True, timeout=60)
                self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
                self.assertEqual(result.stderr, b"")
                output = json.loads(result.stdout)
                self.assertEqual(output["hookSpecificOutput"]["hookEventName"], EVENT_NAMES[argument])
                self.assertIn("sync", output["hookSpecificOutput"]["additionalContext"])
                self.assertIn("spaced repo name", output["hookSpecificOutput"]["additionalContext"])
        self.put_python(root, "windows")
        result = subprocess.run([POWERSHELL, "-NoProfile", "-Command", hooks["SessionStart"][-1]["hooks"][0]["commandWindows"]],
                                cwd=nested, capture_output=True, timeout=60)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b"", b""))


if __name__ == "__main__":
    unittest.main()
