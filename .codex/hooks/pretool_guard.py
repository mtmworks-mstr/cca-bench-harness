"""Apply configured command-prefix denials to Codex PreToolUse events."""
from __future__ import annotations

import json
import re
import shlex
import sys
from pathlib import Path

RULES_FILE = Path(__file__).resolve().with_name("guard_rules.json")


def load_rules() -> list[dict]:
    try:
        rules = json.loads(RULES_FILE.read_text(encoding="utf-8-sig"))["rules"]
        if not isinstance(rules, list):
            raise ValueError("rules must be a list")
        return [rule for rule in rules if isinstance(rule, dict)
                and rule.get("decision") == "forbidden"
                and isinstance(rule.get("pattern"), list) and rule["pattern"]
                and all(isinstance(p, str) or (isinstance(p, list) and p
                        and all(isinstance(x, str) for x in p)) for p in rule["pattern"])]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"pretool_guard: cannot read rules: {exc}", file=sys.stderr)
        return []


def decide(event: dict, rules: list[dict]) -> dict | None:
    data = event.get("tool_input")
    if event.get("tool_name") != "Bash" or not isinstance(data, dict) or not isinstance(data.get("command"), str):
        return None
    lexer = shlex.shlex(data["command"], posix=True, punctuation_chars=";|&\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        tokens = list(lexer)
    except ValueError:
        return None
    segments = [[]]
    for token in tokens:
        if token and all(c in ";|&\n" for c in token):
            segments.append([])
        else:
            segments[-1].append(token)
    for segment in segments:
        while segment and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", segment[0]):
            segment.pop(0)
        for rule in rules:
            pattern = rule["pattern"]
            if len(segment) >= len(pattern) and all(
                token in part if isinstance(part, list) else token == part
                for part, token in zip(pattern, segment)
            ):
                reason = rule.get("justification", "")
                return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                        "permissionDecision": "deny", "permissionDecisionReason": reason if isinstance(reason, str) else ""}}
    return None


def main() -> int:
    try:
        event = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
        result = decide(event, load_rules()) if isinstance(event, dict) else None
        if result:
            print(json.dumps(result))
    except (ValueError, UnicodeError) as exc:
        print(f"pretool_guard: cannot read input: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
