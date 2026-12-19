from __future__ import annotations

import json
import os
import re
from pathlib import Path

from ..common import EXE_NAMES, ID_PATTERN, Outcome
from ..fsutil import is_link
from ..process import ChildResult
from . import validate_workspace_edit_permissions
from .transcripts import (
    Transcript,
    TranscriptUnavailable,
    check_child_id,
    records,
    select_one,
)

def _settings_payload(edit: bool, preflight: bool) -> dict:
    allow_workspace_write = edit and (not preflight)
    deny = ["command(*)"] if allow_workspace_write else ["write_file(*)", "command(*)"]
    return {
        "agentMode": "",
        "toolPermission": "request-review",
        "permissions": {"deny": deny},
    }
_OTHER_ID_KEYS = ("conversationId", "conversation_id", "sessionId", "session_id")


def _format_error(value: object) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        message = value.get("message")
        if isinstance(message, str) and message.strip():
            return message.strip()
        return json.dumps(value, ensure_ascii=False)
    if value is not None:
        return str(value)
    return ""


def _usage_note(data: dict) -> str | None:
    """`result.usage` に数値項目があれば 1 行の使用量メモを返す。"""
    usage = data.get("usage")
    if not isinstance(usage, dict):
        return None
    parts = [
        f"{key}={value}"
        for key, value in usage.items()
        if isinstance(value, (int, float)) and not isinstance(value, bool)
    ]
    return "使用量: " + " ".join(parts) if parts else None


def _parse_ndjson(stdout: bytes) -> tuple[list[dict], str | None]:
    events: list[dict] = []
    for line in stdout.decode("utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except ValueError:
            return events, "NDJSON に解析できない行がある"
        if not isinstance(event, dict):
            return events, "NDJSON の行がオブジェクトではない"
        events.append(event)
    return events, None


def _extract_events(events: list[dict]) -> tuple[list[str], dict | None]:
    init_ids: list[str] = []
    last_result: dict | None = None
    for event in events:
        kind = event.get("event")
        if kind == "init":
            cid = event.get("conversation_id")
            if isinstance(cid, str) and cid:
                init_ids.append(cid)
        elif kind == "result":
            last_result = event
    return init_ids, last_result


def _parse_antigravity(result: ChildResult, preflight: bool) -> Outcome:
    events, parse_error = _parse_ndjson(result.stdout)
    init_ids, last_result = _extract_events(events)
    res_obj = last_result.get("result") if isinstance(last_result, dict) else None
    res_cid = res_obj.get("conversation_id") if isinstance(res_obj, dict) else None
    fallback_id = (
        res_cid
        if isinstance(res_cid, str) and res_cid
        else (init_ids[0] if init_ids else None)
    )
    if parse_error is not None:
        return Outcome(False, parse_error, fallback_id)
    if last_result is None:
        return Outcome(False, "result イベントがない", fallback_id)
    if not isinstance(res_obj, dict):
        return Outcome(False, "result オブジェクトがない", fallback_id)
    status = res_obj.get("status")
    if status != "SUCCESS":
        err = _format_error(res_obj.get("error"))
        reason = f"status が SUCCESS ではない（{status!r}）"
        if err:
            reason += f": {err}"
        return Outcome(False, reason, fallback_id)
    if not isinstance(res_cid, str) or not re.fullmatch(ID_PATTERN, res_cid):
        return Outcome(False, "result.conversation_id が不正または欠損")
    if init_ids and any(cid != res_cid for cid in init_ids):
        return Outcome(False, "init と result の conversation_id が一致しない", res_cid)
    response = res_obj.get("response")
    if not isinstance(response, str) or not response.strip():
        return Outcome(False, "result.response が空または文字列ではない", res_cid)
    note = None if preflight else _usage_note(res_obj)
    return Outcome(True, "", res_cid, response, notes=[note] if note else [])


def _evaluate(
    result: ChildResult, last_message: Path, preflight: bool, expected_id: str | None
) -> Outcome:
    tail = result.stderr.decode("utf-8", errors="replace")[-300:]
    if result.interrupted:
        return Outcome(False, "中断された", stderr_tail=tail)
    if result.timed_out:
        return Outcome(False, "タイムアウト", stderr_tail=tail)
    if result.returncode != 0:
        events: list[dict] = []
        for line in result.stdout.decode("utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict):
                events.append(event)
        init_ids, last_result = _extract_events(events)
        res_obj = last_result.get("result") if isinstance(last_result, dict) else None
        res_cid = res_obj.get("conversation_id") if isinstance(res_obj, dict) else None
        cli_id = (
            res_cid
            if isinstance(res_cid, str) and res_cid
            else (init_ids[0] if init_ids else None)
        )
        err = _format_error(res_obj.get("error")) if isinstance(res_obj, dict) else ""
        reason = f"非ゼロ終了（終了コード {result.returncode}）"
        if err:
            reason += f": {err}"
        return Outcome(False, reason, cli_id=cli_id, stderr_tail=tail)
    outcome = _parse_antigravity(result, preflight)
    outcome.stderr_tail = tail
    if not outcome.ok or preflight:
        return outcome
    if outcome.cli_id != expected_id:
        outcome.ok, outcome.mismatch = (False, True)
        outcome.reason = "再開出力の conversation_id が保存済み ID と一致しない"
    return outcome


def _build_argv(
    exe: str,
    session_id: str | None,
    preflight: bool,
    edit: bool,
    last_message: Path,
    edit_path: str | None = None,
) -> tuple[list[str], str]:
    allow_workspace_write = edit and (not preflight)
    settings_path = last_message.parent / "agy-settings.json"
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    settings_path.write_text(
        json.dumps(_settings_payload(edit, preflight), ensure_ascii=False),
        encoding="utf-8",
    )
    argv = [
        exe,
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--settings",
        str(settings_path),
    ]
    if preflight:
        argv += ["--mode", "plan"]
    if session_id:
        argv += ["--resume", session_id]
    if preflight:
        perm = "--mode plan --settings <settings-file>（read-only）"
    elif allow_workspace_write:
        perm = "--settings <settings-file>（workspace-write (deny command)）"
    else:
        perm = "--settings <settings-file>（read-only）"
    return (argv, perm)


def _format_stdin(prompt: str) -> bytes:
    payload = {"event": "user", "message": {"content": prompt}}
    return (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")


def _history_argv(argv: list[str]) -> list[str]:
    """履歴に残す実 argv。実行ファイルの絶対パスと設定一時ファイルのパスは置換して残さない。"""
    shown = [EXE_NAMES["antigravity"], *argv[1:]]
    for index, value in enumerate(shown[:-1]):
        if value == "--settings":
            shown[index + 1] = "<settings-file>"
    return shown


def _validate_permissions(args) -> None:
    validate_workspace_edit_permissions(args)


def _transcript_root() -> Path:
    """正本の探索の根。~/.gemini/antigravity-cli/brain。"""
    return Path.home() / ".gemini" / "antigravity-cli" / "brain"


def _contains_id(obj: object, pattern: re.Pattern[str]) -> bool:
    stack: list[object] = [obj]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            if pattern.search(item):
                return True
        elif isinstance(item, dict):
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return False


def _find_other_id(obj: object) -> str | None:
    stack: list[object] = [obj]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            for key in _OTHER_ID_KEYS:
                value = item.get(key)
                if isinstance(value, str) and value:
                    return value
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return None


def _identify_transcript(child_id: str, data: bytes) -> str | None:
    pattern = re.compile(rf"(?<![A-Za-z0-9-]){re.escape(child_id)}(?![A-Za-z0-9-])")
    other_id: str | None = None
    for record in records(data):
        if _contains_id(record, pattern):
            return child_id
        if other_id is None:
            other_id = _find_other_id(record)
    return other_id


def _find_transcript(root: Path, child_id: str) -> Transcript:
    """`<根>/<子ID>/.system_generated/logs/transcript.jsonl` を安全要件を満たして探す。"""
    check_child_id(child_id)
    reasons: list[str] = []
    candidates: list[tuple[Path, Path]] = []
    if not os.path.lexists(root):
        reasons.append("正本の置き場所が見つからない")
    elif is_link(root):
        reasons.append("信頼領域のフォルダがリンクのため探索しない")
    elif not root.is_dir():
        reasons.append("正本の置き場所が見つからない")
    else:
        try:
            with os.scandir(root) as entries:
                matched = [entry for entry in entries if entry.name == child_id]
        except OSError:
            raise TranscriptUnavailable("正本の置き場所を列挙できなかった") from None
        for entry in matched:
            session_dir = Path(entry.path)
            if is_link(session_dir):
                reasons.append("リンクのフォルダは探索しない")
                continue
            if not entry.is_dir(follow_symlinks=False):
                continue
            sys_dir = session_dir / ".system_generated"
            logs_dir = sys_dir / "logs"
            file = logs_dir / "transcript.jsonl"
            if any(is_link(folder) for folder in (sys_dir, logs_dir) if os.path.lexists(folder)):
                reasons.append("リンクのフォルダは探索しない")
                continue
            if not (sys_dir.is_dir() and logs_dir.is_dir()):
                continue
            if not os.path.lexists(file):
                continue
            if is_link(file):
                reasons.append("候補がリンクのため除外した")
            elif file.is_file():
                candidates.append((file, root))
        if not candidates and not reasons:
            reasons.append("候補が見つからない")
    return select_one(
        candidates,
        child_id,
        lambda data: _identify_transcript(child_id, data),
        reasons,
    )


class CLIAdapter:
    build_argv = staticmethod(_build_argv)
    format_stdin = staticmethod(_format_stdin)
    evaluate = staticmethod(_evaluate)
    history_argv = staticmethod(_history_argv)
    validate_permissions = staticmethod(_validate_permissions)
    transcript_root = staticmethod(_transcript_root)
    find_transcript = staticmethod(_find_transcript)
