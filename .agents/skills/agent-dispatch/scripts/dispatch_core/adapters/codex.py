from __future__ import annotations

import json
import os
import re
from pathlib import Path

from ..common import EXE_NAMES, Outcome, Refused
from ..fsutil import is_link
from ..process import ChildResult
from .transcripts import (
    Transcript,
    TranscriptUnavailable,
    check_child_id,
    records,
    select_one,
    trusted_region,
)


def _parse_codex(
    result: ChildResult, last_message: Path, preflight: bool
) -> tuple[Outcome, list[str]]:
    thread_ids: list[str] = []
    types: set[str] = set()
    for line in result.stdout.decode("utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except ValueError:
            return Outcome(False, "JSONL に解析できない行がある"), thread_ids
        if not isinstance(event, dict):
            return Outcome(False, "JSONL の行がオブジェクトではない"), thread_ids
        kind = event.get("type")
        types.add(kind if isinstance(kind, str) else "")
        if (
            kind == "thread.started"
            and isinstance(event.get("thread_id"), str)
            and event["thread_id"]
        ):
            thread_ids.append(event["thread_id"])
    cli_id = thread_ids[0] if thread_ids else None
    if "turn.failed" in types or "error" in types:
        return Outcome(
            False, "turn.failed または error イベントがある", cli_id
        ), thread_ids
    if "turn.completed" not in types:
        return Outcome(False, "turn.completed がない", cli_id), thread_ids
    try:
        answer = last_message.read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return Outcome(
            False, "--output-last-message のファイルがない", cli_id
        ), thread_ids
    if preflight:
        if len(thread_ids) != 1:
            return Outcome(False, "thread.started が 1 件ではない", cli_id), thread_ids
        if not answer.strip():
            return Outcome(False, "プリフライトの回答が空", cli_id), thread_ids
    return Outcome(True, "", cli_id, answer.rstrip("\n")), thread_ids


def _evaluate(
    result: ChildResult, last_message: Path, preflight: bool, expected_id: str | None
) -> Outcome:
    tail = result.stderr.decode("utf-8", errors="replace")[-300:]
    if result.interrupted:
        return Outcome(False, "中断された", stderr_tail=tail)
    if result.timed_out:
        return Outcome(False, "タイムアウト", stderr_tail=tail)
    if result.returncode != 0:
        return Outcome(
            False, f"非ゼロ終了（終了コード {result.returncode}）", stderr_tail=tail
        )
    thread_ids: list[str] = []
    outcome, thread_ids = _parse_codex(result, last_message, preflight)
    outcome.stderr_tail = tail
    if not outcome.ok or preflight:
        return outcome
    if not thread_ids:
        outcome.unconfirmed = True
        outcome.notes.append("再開出力に thread.started がなく、この回の ID は未確認")
    elif any(value != expected_id for value in thread_ids):
        outcome.ok, outcome.mismatch = (False, True)
        outcome.reason = "再開出力の thread_id が保存済み ID と一致しない"
    if outcome.ok and (not outcome.answer.strip()):
        outcome.answer = "応答なし"
    return outcome


def _build_argv(
    exe: str,
    session_id: str | None,
    preflight: bool,
    edit: bool,
    last_message: Path,
    edit_path: str | None = None,
) -> tuple[list[str], str]:
    sandbox = "workspace-write" if edit and (not preflight) else "read-only"
    argv = [exe, "exec", "--sandbox", sandbox]
    if session_id:
        argv.append("resume")
    argv += ["--json", "--output-last-message", str(last_message)]
    if session_id:
        argv.append(session_id)
    argv.append("-")
    return (argv, f"--sandbox {sandbox}")


def _history_argv(argv: list[str]) -> list[str]:
    """履歴に残す実 argv。実行ファイルの絶対パスと一時ファイルのパスは、ローカルの値を残さないよう置き換える。"""
    shown = [EXE_NAMES["codex"], *argv[1:]]
    for index, value in enumerate(shown[:-1]):
        if value == "--output-last-message":
            shown[index + 1] = "<last-message-file>"
    return shown


def _validate_permissions(args):
    allow_values, path_values = (args.allow_edit or [], args.edit_path or [])
    if path_values:
        raise Refused("--edit-path は依頼先が Claude Code のときだけ使えます。")
    args.allow_edit = allow_values[-1] if allow_values else None
    if args.allow_edit is not None and (not args.allow_edit.strip()):
        raise Refused("--allow-edit にはユーザーが許可した発言の原文が必要です。")


def _transcript_root() -> Path:
    """正本の探索の根。CODEX_HOME、未設定なら ~/.codex。"""
    value = os.environ.get("CODEX_HOME")
    return Path(value) if value else Path.home() / ".codex"


def _transcript_identity(data: bytes) -> str | None:
    for record in records(data):
        payload = record.get("payload")
        if record.get("type") == "session_meta" and isinstance(payload, dict):
            value = payload.get("id")
            return value if isinstance(value, str) else None
    return None


def _scan(
    folder: Path,
    region: Path,
    pattern: re.Pattern,
    child_id: str,
    recursive: bool,
    found: list[tuple[Path, Path]],
    reasons: list[str],
) -> None:
    """folder の下で rollout-*-<子ID>.jsonl を集める。リンクは辿らない。"""
    try:
        with os.scandir(folder) as entries:
            items = sorted(entries, key=lambda entry: entry.name)
    except OSError:
        raise TranscriptUnavailable("正本の置き場所を列挙できなかった") from None
    for entry in items:
        path = Path(entry.path)
        if is_link(path):
            if pattern.fullmatch(entry.name):
                reasons.append("候補がリンクのため除外した")
            elif recursive and entry.is_dir():
                reasons.append("リンクのフォルダは探索しない")
        elif entry.is_dir(follow_symlinks=False):
            if recursive:
                _scan(path, region, pattern, child_id, recursive, found, reasons)
        elif pattern.fullmatch(entry.name) and entry.is_file(follow_symlinks=False):
            found.append((path, region))
        elif entry.name.startswith("rollout-") and child_id in entry.name:
            reasons.append("対象外の形式（圧縮・revert など）の候補だけがある")


def _find_transcript(root: Path, child_id: str) -> Transcript:
    """`<根>/sessions/**/rollout-*-<子ID>.jsonl` と `<根>/archived_sessions/rollout-*-<子ID>.jsonl` を探す。

    `_<rollout_id>` 付き（revert の産物）と `.jsonl.zst` は名前が一致せず対象外になる。
    """
    check_child_id(child_id)
    pattern = re.compile(rf"rollout-.+-{re.escape(child_id)}\.jsonl")
    reasons: list[str] = []
    candidates: list[tuple[Path, Path]] = []
    found_region = False
    for name, recursive in (("sessions", True), ("archived_sessions", False)):
        region = trusted_region(root, name, reasons)
        if region is not None:
            found_region = True
            _scan(region, region, pattern, child_id, recursive, candidates, reasons)
    if not found_region and not reasons:
        reasons.append("正本の置き場所が見つからない")
    return select_one(candidates, child_id, _transcript_identity, reasons)


class CLIAdapter:
    build_argv = staticmethod(_build_argv)
    evaluate = staticmethod(_evaluate)
    history_argv = staticmethod(_history_argv)
    validate_permissions = staticmethod(_validate_permissions)
    transcript_root = staticmethod(_transcript_root)
    find_transcript = staticmethod(_find_transcript)
