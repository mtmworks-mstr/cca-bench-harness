from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from .adapters import Adapter, claude, codex
from .common import AGENT_TYPES, EXE_NAMES, TARGET_OF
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
    target = TARGET_OF[args.caller]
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
}


def _evaluate(target, result, last_message, preflight, expected_id):
    return ADAPTERS[target].evaluate(result, last_message, preflight, expected_id)


def _build_argv(target, exe, session_id, preflight, edit, last_message, edit_path=None):
    return ADAPTERS[target].build_argv(
        exe, session_id, preflight, edit, last_message, edit_path
    )


def _history_argv(target, argv):
    return ADAPTERS[target].history_argv(argv)


def _transcript_root(target):
    return ADAPTERS[target].transcript_root()


def _find_transcript(target, child_id, root=None):
    """root を省略すると環境変数（CODEX_HOME・CLAUDE_CONFIG_DIR）か既定のホームを使う。"""
    return ADAPTERS[target].find_transcript(root or _transcript_root(target), child_id)
