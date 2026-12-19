from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from .adapters import Adapter, antigravity, claude, codex, format_stdin
from .common import AGENT_TYPES, EXE_NAMES, TARGET_OF, Refused
from .discovery import discover


def _resolve_exe(name: str, override: str | None) -> str | None:
    if override:
        return override if Path(override).exists() else shutil.which(override)
    return shutil.which(EXE_NAMES[name])


def _version(exe: str) -> str | None:
    try:
        done = subprocess.run(
            [exe, "--version"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = done.stdout.decode("utf-8", errors="replace").strip().splitlines()
    return lines[0] if done.returncode == 0 and lines else None


def cmd_detect(args, root: Path) -> dict:
    target = getattr(args, "target", None) or TARGET_OF.get(args.caller)
    if not target:
        raise Refused(
            f"{args.caller} が親のときは --target で依頼先を指定してください。"
        )
    if target == args.caller:
        raise Refused(
            "同種の CLI への依頼は対象外です。異種の CLI だけを指定できます。"
        )
    selectable, errors = discover(target, root)
    return {
        "ok": True,
        "caller": args.caller,
        "target": target,
        "targets": selectable,
        "errors": errors,
        "unavailable": [] if selectable else [target],
        "message": "依頼先の候補"
        if selectable
        else "利用できる異種 CLI がありません。",
    }


ADAPTERS: dict[str, Adapter] = {
    "codex": codex.CLIAdapter(),
    "claude": claude.CLIAdapter(),
    "antigravity": antigravity.CLIAdapter(),
}


def _evaluate(target, result, last_message, preflight, expected_id):
    return ADAPTERS[target].evaluate(result, last_message, preflight, expected_id)


def _build_argv(target, exe, session_id, preflight, edit, last_message, edit_path=None):
    return ADAPTERS[target].build_argv(
        exe, session_id, preflight, edit, last_message, edit_path
    )


def _history_argv(target, argv):
    return ADAPTERS[target].history_argv(argv)


def _format_stdin(target: str, prompt: str) -> bytes:
    return format_stdin(ADAPTERS[target], prompt)


def _transcript_root(target):
    return ADAPTERS[target].transcript_root()


def _find_transcript(target, child_id, root=None):
    """root を省略すると環境変数（CODEX_HOME・CLAUDE_CONFIG_DIR）か既定のホームを使う。"""
    return ADAPTERS[target].find_transcript(root or _transcript_root(target), child_id)
