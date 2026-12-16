"""Local regression checks for the Codex command guard."""
import importlib.util
import json
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("codex_guard", ROOT / ".codex/hooks/pretool_guard.py")
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


class GuardTests(unittest.TestCase):
    def event(self, command):
        return {"tool_name": "Bash", "tool_input": {"command": command}}

    def test_empty_and_examples_are_inactive(self):
        with patch.object(guard, "RULES_FILE", ROOT / ".codex/hooks/guard_rules.json"):
            self.assertIsNone(guard.decide(self.event("git push"), guard.load_rules()))
        self.assertIsNone(guard.decide(self.event("git push"), []))

    def test_registration_and_initial_rules(self):
        settings = json.loads((ROOT / ".codex/hooks.json").read_text(encoding="utf-8-sig"))
        groups = settings["hooks"]["PreToolUse"]
        guard_groups = [g for g in groups if any(".codex/hooks/pretool_guard.py" in h.get("command", "") for h in g["hooks"])]
        self.assertEqual(len(guard_groups), 1)
        self.assertIs(guard_groups[0], groups[0])
        self.assertEqual(groups[0]["matcher"], "Bash")
        hook, = groups[0]["hooks"]
        self.assertEqual(hook["type"], "command")
        self.assertEqual(hook["timeout"], 10)
        for key in ("command", "commandWindows"):
            self.assertIn(".codex/hooks/pretool_guard.py", hook[key])
        data = json.loads((ROOT / ".codex/hooks/guard_rules.json").read_text(encoding="utf-8-sig"))
        self.assertEqual(data["rules"], [])
        self.assertTrue(data["_examples"])

    def test_configured_rule_and_token_boundary(self):
        rules = [{"pattern": ["git", ["push", "send"]], "decision": "forbidden", "justification": "blocked"}]
        for command in ("git push origin", "echo ok; git send", "echo ok\ngit push"):
            self.assertEqual(guard.decide(self.event(command), rules)["hookSpecificOutput"]["permissionDecision"], "deny")
        for command in ("git pushy", "echo git push"):
            self.assertIsNone(guard.decide(self.event(command), rules))


if __name__ == "__main__":
    unittest.main()
