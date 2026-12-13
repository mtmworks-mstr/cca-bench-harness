"""Antigravity PreToolUse guard: sensitive path protection and command-prefix rules.

Input: Antigravity PreToolUse camelCase JSON on stdin (`toolCall.name`, `toolCall.args`).
Output: exit 0 with strict protojson (`{"decision": ..., "reason": ...}`), or nothing to allow.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

RULES_FILE = Path(__file__).absolute().with_name("guard_rules.json")

FILE_TOOLS = ("read_file", "edit_file", "write_file")
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
SENSITIVE_BASE = re.compile(r"\.env(\.[^/\\]*|\*)?", re.IGNORECASE)
SENSITIVE_PATH = re.compile(
    r"(^|[/\\:~=])\.(ssh|aws|gnupg|kube|docker)([/\\]|$)"
    r"|/etc/(shadow|sudoers)"
    r"|(^|[/\\:=])id_(rsa|dsa|ecdsa|ed25519)"
    r"|\.(pem|key)$",
    re.IGNORECASE,
)


def check_sensitive_path(value: str) -> str | None:
    """Return a deny reason if value names a .env file (except .env.example) or credential path."""
    base = re.split(r"[/\\:=]", value)[-1]
    if (SENSITIVE_BASE.fullmatch(base) and base.lower() != ".env.example") or SENSITIVE_PATH.search(value):
        return f"access to sensitive path is denied: {value}"
    return None


def split_command(command: str) -> list[list[str]]:
    """Split a shell command into segments of tokens, preserving Windows backslashes."""
    segments: list[list[str]] = [[]]
    buf: list[str] = []
    has_buf = False

    def end_token() -> None:
        nonlocal buf, has_buf
        if has_buf:
            segments[-1].append("".join(buf))
        buf, has_buf = [], False

    def end_segment() -> None:
        end_token()
        segments.append([])

    i, n = 0, len(command)
    while i < n:
        c = command[i]
        nxt = command[i + 1] if i + 1 < n else ""
        if c in " \t\r":
            end_token()
        elif c == "\n":
            end_segment()
        elif c == "'":
            end = command.find("'", i + 1)
            if end < 0:
                buf.append(command[i + 1:])
                has_buf = True
                break
            buf.append(command[i + 1:end])
            has_buf = True
            i = end
        elif c == '"':
            has_buf = True
            i += 1
            while i < n and command[i] != '"':
                ch = command[i]
                if ch == "\\" and i + 1 < n and command[i + 1] in ('"', "\\"):
                    buf.append(command[i + 1])
                    i += 2
                    continue
                buf.append(ch)
                i += 1
        elif c == "\\":
            if nxt == "\n":
                i += 1
            else:
                buf.append(c)
                has_buf = True
        elif c == ";":
            end_segment()
        elif c in ("&", "|"):
            if nxt == c:
                i += 1
            end_segment()
        elif c in "<>()":
            end_token()
        else:
            buf.append(c)
            has_buf = True
        i += 1
    end_token()
    return [segment for segment in segments if segment]


def load_rules(path: Path = RULES_FILE) -> list[dict]:
    """Load valid rules; broken files or entries are skipped (fail open) with one stderr line."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError("rules file must be a JSON object")
        raw = data["rules"]
        if not isinstance(raw, list):
            raise ValueError("rules must be a list")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"pretool_guard: cannot read the rules file, no rules applied: {exc}", file=sys.stderr)
        return []
    rules: list[dict] = []
    for index, rule in enumerate(raw):
        try:
            if not isinstance(rule, dict):
                raise TypeError("rule must be an object")
            pattern = rule["pattern"]
            if (
                not isinstance(pattern, list)
                or not pattern
                or any(
                    not (
                        isinstance(part, str)
                        or (isinstance(part, list) and part and all(isinstance(item, str) for item in part))
                    )
                    for part in pattern
                )
            ):
                raise ValueError("pattern")
            if rule["decision"] not in ("prompt", "forbidden"):
                raise ValueError("decision")
            rules.append(rule)
        except (KeyError, TypeError, ValueError) as exc:
            print(f"pretool_guard: rule {index} is invalid and ignored: {exc}", file=sys.stderr)
    return rules


def _prefix_matches(pattern: list, tokens: list[str]) -> bool:
    if len(tokens) < len(pattern):
        return False
    return all(token in part if isinstance(part, list) else token == part for part, token in zip(pattern, tokens))


def _match_segments(rules: list[dict], segments: list[list[str]]) -> dict | None:
    best: dict | None = None
    for tokens in segments:
        while tokens and ASSIGNMENT.match(tokens[0]):
            tokens = tokens[1:]
        for rule in rules:
            if _prefix_matches(rule["pattern"], tokens):
                if rule["decision"] == "forbidden":
                    return rule
                best = best or rule
    return best


def match_rules(rules: list[dict], command: str) -> dict | None:
    """Return the strictest matching rule (forbidden over prompt) for any segment of the command."""
    return _match_segments(rules, split_command(command))


def decide(event: dict, rules: list[dict] | None = None) -> dict | None:
    """Return a strict protojson decision dict for an Antigravity PreToolUse event, or None to allow."""
    tool_call = event.get("toolCall")
    if not isinstance(tool_call, dict):
        return None
    name = tool_call.get("name")
    args = tool_call.get("args")
    if not isinstance(args, dict):
        args = {}

    if name in FILE_TOOLS:
        path = args.get("Path") or args.get("path")
        if isinstance(path, str) and path:
            reason = check_sensitive_path(path)
            if reason:
                return {"decision": "deny", "reason": reason}
        return None

    if name == "run_command":
        command = args.get("CommandLine") or args.get("commandLine") or args.get("command")
        if not (isinstance(command, str) and command):
            return None
        segments = split_command(command)
        for tokens in segments:
            for token in tokens:
                reason = check_sensitive_path(token)
                if reason:
                    return {"decision": "deny", "reason": reason}
        active_rules = load_rules(RULES_FILE) if rules is None else rules
        rule = _match_segments(active_rules, segments)
        if rule:
            decision = "deny" if rule["decision"] == "forbidden" else "ask"
            justification = rule.get("justification") if isinstance(rule.get("justification"), str) else ""
            prefix = " ".join(part if isinstance(part, str) else "|".join(part) for part in rule["pattern"])
            return {"decision": decision, "reason": f"{justification} (rule: {prefix})".strip()}

    return None


def check_rules() -> int:
    """Self-check match / not_match examples of every rule."""
    rules = load_rules(RULES_FILE)
    failed = 0
    for rule in rules:
        for example in rule.get("match") or []:
            if match_rules([rule], example) is None:
                print(f"match example does not match: {example}", file=sys.stderr)
                failed += 1
        for example in rule.get("not_match") or []:
            if match_rules([rule], example) is not None:
                print(f"not_match example matches: {example}", file=sys.stderr)
                failed += 1
    print(f"rules: {len(rules)}, mismatches: {failed}")
    return 1 if failed else 0


def main() -> int:
    if sys.argv[1:] == ["check-rules"]:
        return check_rules()
    try:
        event = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
        if not isinstance(event, dict):
            raise ValueError("hook input must be an object")
    except (OSError, ValueError, UnicodeError) as exc:
        print(f"pretool_guard: cannot read the input, no judgment: {exc}", file=sys.stderr)
        return 0
    try:
        result = decide(event)
    except Exception as exc:  # fail open on unexpected judgment errors
        print(f"pretool_guard: judgment failed, allowing: {exc}", file=sys.stderr)
        return 0
    if isinstance(result, dict):
        print(json.dumps(result, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
