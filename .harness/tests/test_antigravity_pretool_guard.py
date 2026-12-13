"""Local behavior checks for the Antigravity PreToolUse guard hook."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / ".agents/hooks/pretool_guard.py"
RULES = ROOT / ".agents/hooks/guard_rules.json"
HOOKS_JSON = ROOT / ".agents/hooks.json"

spec = importlib.util.spec_from_file_location("antigravity_pretool_guard", SCRIPT)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


def file_event(tool_name: str, path: str, key: str = "Path") -> dict:
    return {"toolCall": {"name": tool_name, "args": {key: path}}}


def command_event(command: str, key: str = "CommandLine") -> dict:
    return {"toolCall": {"name": "run_command", "args": {key: command}}}


def decision(result: dict | None) -> str | None:
    return None if result is None else result["decision"]


class FileToolTests(unittest.TestCase):
    def test_sensitive_paths_are_denied_for_file_tools(self) -> None:
        sensitive_paths = (
            ".env",
            ".env.local",
            ".ENV",
            "sub/.env.production",
            r"C:\work\.env",
            "~/.ssh/id_rsa",
            "server.pem",
            "private.key",
        )
        for tool in ("read_file", "edit_file", "write_file"):
            for key in ("Path", "path"):
                for path in sensitive_paths:
                    with self.subTest(tool=tool, key=key, path=path):
                        result = guard.decide(file_event(tool, path, key), [])
                        self.assertIsNotNone(result)
                        self.assertEqual(set(result), {"decision", "reason"})
                        self.assertEqual(result["decision"], "deny")
                        self.assertTrue(result["reason"])

    def test_allowed_paths_are_not_denied_for_file_tools(self) -> None:
        allowed_paths = (
            ".env.example",
            ".ENV.EXAMPLE",
            "README.md",
            "sub/.env.example",
        )
        for tool in ("read_file", "edit_file", "write_file"):
            for key in ("Path", "path"):
                for path in allowed_paths:
                    with self.subTest(tool=tool, key=key, path=path):
                        self.assertIsNone(guard.decide(file_event(tool, path, key), []))

    def test_missing_or_invalid_args_fail_open_for_file_tools(self) -> None:
        for event in (
            {},
            {"toolCall": None},
            {"toolCall": {"name": "read_file", "args": None}},
            {"toolCall": {"name": "read_file", "args": {}}},
            {"toolCall": {"name": "read_file", "args": {"Path": ""}}},
            {"toolCall": {"name": "read_file", "args": {"Path": 123}}},
            {"toolCall": {"name": "unknown_tool", "args": {"Path": ".env"}}},
        ):
            with self.subTest(event=event):
                self.assertIsNone(guard.decide(event, []))


class RunCommandSecretTests(unittest.TestCase):
    def test_sensitive_paths_in_windows_and_posix_commands_are_denied(self) -> None:
        denied_commands = (
            r"type .\.env",
            r"Get-Content C:\work\.env",
            r'Get-Content "C:\work\my app\.env.local"',
            r"type C:\Users\u\.ssh\id_rsa",
            "cat .env",
            "git show HEAD:.env",
            "cat server.pem",
            "FOO=.env echo ok",
        )
        for key in ("CommandLine", "commandLine", "command"):
            for command in denied_commands:
                with self.subTest(key=key, command=command):
                    result = guard.decide(command_event(command, key), [])
                    self.assertIsNotNone(result)
                    self.assertEqual(set(result), {"decision", "reason"})
                    self.assertEqual(result["decision"], "deny")
                    self.assertTrue(result["reason"])

    def test_allowed_commands_with_example_env_or_normal_args(self) -> None:
        allowed_commands = (
            r"type .\.env.example",
            "cat .env.example",
            "git status",
        )
        for key in ("CommandLine", "commandLine", "command"):
            for command in allowed_commands:
                with self.subTest(key=key, command=command):
                    self.assertIsNone(guard.decide(command_event(command, key), []))


class RuleTests(unittest.TestCase):
    def rule(self, **kwargs) -> dict:
        return {
            "pattern": ["git", "push"],
            "decision": "prompt",
            "justification": "check",
            **kwargs,
        }

    def test_rule_decisions_priority_alternatives_and_separators(self) -> None:
        rules = [
            self.rule(),
            self.rule(
                pattern=["git", "push", "origin", "release"],
                decision="forbidden",
                justification="no release",
            ),
        ]
        ask_result = guard.decide(command_event("git push origin main"), rules)
        self.assertEqual(decision(ask_result), "ask")
        self.assertEqual(set(ask_result), {"decision", "reason"})
        self.assertIn("check", ask_result["reason"])

        deny_result = guard.decide(command_event("git push origin release"), rules)
        self.assertEqual(decision(deny_result), "deny")
        self.assertEqual(set(deny_result), {"decision", "reason"})
        self.assertIn("no release", deny_result["reason"])

        # forbidden takes precedence over prompt across segments regardless of rule order.
        self.assertEqual(
            decision(guard.decide(command_event("git push origin main && git push origin release"), rules)),
            "deny",
        )
        self.assertEqual(
            decision(guard.decide(command_event("git push origin release; git push origin main"), rules)),
            "deny",
        )

        # Environment variable prefix and shell separators.
        for cmd in (
            "FOO=1 git push",
            "echo ok; git push",
            "echo ok & git push",
            "echo ok && git push",
            "echo ok | git push",
            "echo ok || git push",
            "echo ok\ngit push",
        ):
            with self.subTest(cmd=cmd):
                self.assertEqual(decision(guard.decide(command_event(cmd), rules)), "ask")

        # Token boundaries and unrelated commands must not match.
        for cmd in ("git status", "git pushy", "echo git push"):
            with self.subTest(cmd=cmd):
                self.assertIsNone(guard.decide(command_event(cmd), rules))

        # OR pattern list.
        alt_rules = [self.rule(pattern=["git", ["push", "pull"]])]
        self.assertEqual(decision(guard.decide(command_event("git pull"), alt_rules)), "ask")
        self.assertIsNone(guard.decide(command_event("git fetch"), alt_rules))

        # Command rules do not apply to file tools.
        self.assertIsNone(guard.decide({"toolCall": {"name": "read_file", "args": {"CommandLine": "git push"}}}, rules))

    def test_broken_rule_does_not_disable_valid_rules(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            temp_root = Path(temp).resolve()
            path = temp_root / "guard_rules.json"
            path.write_text(
                json.dumps(
                    {
                        "rules": [
                            5,
                            {"pattern": [], "decision": "prompt"},
                            {"pattern": ["git"], "decision": "allow"},
                            self.rule(),
                        ]
                    }
                ),
                encoding="utf-8",
            )
            loaded = guard.load_rules(path)
            self.assertEqual(len(loaded), 1)
            self.assertEqual(decision(guard.decide(command_event("git push"), loaded)), "ask")

    def test_check_rules_and_broken_or_missing_rules_file(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            temp_root = Path(temp).resolve()
            hooks = temp_root / "hooks"
            hooks.mkdir()
            script = hooks / "pretool_guard.py"
            shutil.copyfile(SCRIPT, script)
            rules_path = hooks / "guard_rules.json"

            # Mismatch case -> exit 1
            rules_path.write_text(
                json.dumps({"rules": [self.rule(match=["git status"], not_match=["git push x"])]}),
                encoding="utf-8",
            )
            mismatch = subprocess.run(
                [sys.executable, "-X", "utf8", str(script), "check-rules"],
                capture_output=True,
            )
            self.assertEqual(mismatch.returncode, 1)
            stderr = mismatch.stderr.decode("utf-8", errors="replace")
            self.assertIn("git status", stderr)
            self.assertIn("git push x", stderr)

            # Matching case -> exit 0
            rules_path.write_text(
                json.dumps({"rules": [self.rule(match=["git push x"], not_match=["git status"])]}),
                encoding="utf-8",
            )
            matched = subprocess.run(
                [sys.executable, "-X", "utf8", str(script), "check-rules"],
                capture_output=True,
            )
            self.assertEqual(matched.returncode, 0, matched.stderr.decode("utf-8", errors="replace"))
            self.assertIn("rules: 1, mismatches: 0", matched.stdout.decode("utf-8", errors="replace"))

            ask_payload = json.dumps(command_event("git push")).encode("utf-8")
            ask_result = subprocess.run(
                [sys.executable, "-X", "utf8", str(script)],
                input=ask_payload,
                capture_output=True,
            )
            self.assertEqual(ask_result.returncode, 0)
            self.assertEqual(decision(json.loads(ask_result.stdout.decode("utf-8"))), "ask")

            # Broken guard_rules.json -> fail-open (exit 0, empty stdout, stderr starts with pretool_guard:)
            for broken in (
                "{broken",
                "[]",
                '{"rules": 5}',
                '{"rules": [{"pattern": [], "decision": "prompt"}, {"pattern": ["git"], "decision": "allow"}, 5]}',
            ):
                with self.subTest(broken=broken):
                    rules_path.write_text(broken, encoding="utf-8")
                    res = subprocess.run(
                        [sys.executable, "-X", "utf8", str(script)],
                        input=ask_payload,
                        capture_output=True,
                    )
                    self.assertEqual((res.returncode, res.stdout), (0, b""), broken)
                    self.assertTrue(
                        res.stderr.decode("utf-8", errors="replace").startswith("pretool_guard:"),
                        broken,
                    )

            # Missing guard_rules.json -> fail-open
            rules_path.unlink()
            missing = subprocess.run(
                [sys.executable, "-X", "utf8", str(script)],
                input=ask_payload,
                capture_output=True,
            )
            self.assertEqual((missing.returncode, missing.stdout), (0, b""))
            self.assertTrue(
                missing.stderr.decode("utf-8", errors="replace").startswith("pretool_guard:")
            )


class ProcessTests(unittest.TestCase):
    def run_hook(self, payload: bytes) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            [sys.executable, "-X", "utf8", str(SCRIPT)],
            input=payload,
            capture_output=True,
        )

    def test_bom_and_japanese_path_output_contract(self) -> None:
        allowed_payload = b"\xef\xbb\xbf" + json.dumps(file_event("read_file", "README.md")).encode("utf-8")
        allowed = self.run_hook(allowed_payload)
        self.assertEqual((allowed.returncode, allowed.stdout), (0, b""))

        jp_path = r"C:\work\秘密フォルダ\.env"
        denied_payload = b"\xef\xbb\xbf" + json.dumps(
            file_event("read_file", jp_path), ensure_ascii=False
        ).encode("utf-8")
        denied = self.run_hook(denied_payload)
        self.assertEqual(denied.returncode, 0, denied.stderr.decode("utf-8", errors="replace"))
        stdout_ascii = denied.stdout.decode("ascii")
        output = json.loads(stdout_ascii)
        self.assertEqual(set(output), {"decision", "reason"})
        self.assertEqual(output["decision"], "deny")
        self.assertIn(jp_path, output["reason"])

    def test_broken_input_fails_open(self) -> None:
        for payload in (b"", b"bad", b"[]", b"null", b"\xff\xfe"):
            with self.subTest(payload=payload):
                result = self.run_hook(payload)
                self.assertEqual((result.returncode, result.stdout), (0, b""), payload)
                self.assertTrue(
                    result.stderr.decode("utf-8", errors="replace").startswith("pretool_guard:"),
                    payload,
                )

    def test_configured_hook_command_in_isolated_spaced_repo(self) -> None:
        if not shutil.which("uv"):
            self.skipTest("uv is required")
        shell_prefix = ["cmd", "/c"] if os.name == "nt" else ["sh", "-c"]
        if not shutil.which(shell_prefix[0]):
            self.skipTest(f"{shell_prefix[0]} is required")

        hooks_config = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))
        hook = hooks_config["pretool-guard"]["PreToolUse"][0]["hooks"][0]
        command = hook["command"]
        timeout_sec = hook["timeout"]

        with tempfile.TemporaryDirectory() as temp:
            temp_root = Path(temp).resolve()
            repo = temp_root / "repo with space"
            agents_dir = repo / ".agents"
            hooks_dir = agents_dir / "hooks"
            hooks_dir.mkdir(parents=True)

            shutil.copy2(ROOT / "pyproject.toml", repo / "pyproject.toml")
            shutil.copy2(ROOT / "uv.lock", repo / "uv.lock")
            shutil.copy2(SCRIPT, hooks_dir / "pretool_guard.py")
            shutil.copy2(RULES, hooks_dir / "guard_rules.json")

            env = {k: v for k, v in os.environ.items() if k not in ("VIRTUAL_ENV", "UV_CACHE_DIR")}
            env["PYTHONUTF8"] = "1"

            deny_payload = json.dumps(file_event("read_file", ".env")).encode("utf-8")
            start = time.monotonic()
            deny_res = subprocess.run(
                shell_prefix + [command],
                cwd=agents_dir,
                input=deny_payload,
                capture_output=True,
                env=env,
            )
            elapsed = time.monotonic() - start
            self.assertEqual(deny_res.returncode, 0, deny_res.stderr.decode("utf-8", errors="replace"))
            self.assertLess(elapsed, timeout_sec)
            deny_output = json.loads(deny_res.stdout.decode("ascii"))
            self.assertEqual(set(deny_output), {"decision", "reason"})
            self.assertEqual(deny_output["decision"], "deny")
            self.assertFalse((agents_dir / "uv.cache").exists())

            allow_payload = json.dumps(file_event("read_file", "README.md")).encode("utf-8")
            allow_res = subprocess.run(
                shell_prefix + [command],
                cwd=agents_dir,
                input=allow_payload,
                capture_output=True,
                env=env,
            )
            self.assertEqual(allow_res.returncode, 0, allow_res.stderr.decode("utf-8", errors="replace"))
            self.assertEqual(allow_res.stdout, b"")
            self.assertFalse((agents_dir / "uv.cache").exists())


if __name__ == "__main__":
    unittest.main()
