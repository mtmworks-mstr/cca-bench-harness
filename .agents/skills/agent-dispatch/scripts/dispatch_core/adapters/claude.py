from __future__ import annotations

import json
import os
import stat
import unicodedata
from pathlib import Path

from ..common import EXE_NAMES, Outcome, Refused
from ..fsutil import is_link as _is_link
from ..process import ChildResult
from .transcripts import (
    Transcript,
    TranscriptUnavailable,
    check_child_id,
    records,
    select_one,
    trusted_region,
)

EDIT_DENY_REL = ".agents/skills/agent-dispatch/edit-deny.json"
EDIT_DENY_SCHEMA = 1
_WINDOWS_RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{n}" for n in "0123456789\u00b9\u00b2\u00b3"),
    *(f"LPT{n}" for n in "0123456789\u00b9\u00b2\u00b3"),
}


def _normalize_rel(value, label: str, allow_folder_mark: bool = False) -> str:
    """Git ルートからの相対パスを文字列として検査し、スラッシュ区切りの形で返す（OS に依存しない）。

    絶対パス・ドライブ・UNC・バックスラッシュ・空/`.`/`..` の構成要素・許容外の文字・Windows 予約名を拒否する。
    allow_folder_mark なら末尾の `/` を1つだけ許し、返す値からは外す。
    """
    if not isinstance(value, str) or not value:
        raise Refused(f"{label}が空、または文字列ではありません。")
    text = value
    if allow_folder_mark and text.endswith("/"):
        text = text[:-1]
    if not text:
        raise Refused(f"{label}が空です: {value!r}")
    for part in text.split("/"):
        if part in ("", ".", ".."):
            raise Refused(
                f"{label}に空・`.`・`..` の構成要素や絶対パスは使えません: {value!r}"
            )
        if part != part.strip(" ") or part.endswith("."):
            raise Refused(
                f"{label}の構成要素の前後の空白と末尾のピリオドは使えません: {value!r}"
            )
        previous = ""
        for ch in part:
            kind = unicodedata.category(ch)[0]
            # 結合文字は、直前が文字・数・結合文字のときだけ許す（先頭や空白・記号の直後の不可視文字を通さない）。
            if kind == "M":
                allowed = previous in ("L", "N", "M")
            else:
                allowed = kind in "LN" or ch in " .-_"
            if not allowed:
                raise Refused(
                    f"{label}に使えない文字があります（文字・数・半角空白・`.`・`-`・`_` と、文字や数に続く結合文字だけ使えます）: {value!r}"
                )
            previous = kind if kind in "LMN" else ""
        if part.split(".")[0].rstrip(" ").upper() in _WINDOWS_RESERVED:
            raise Refused(f"{label}に Windows の予約デバイス名が含まれます: {value!r}")
    return text


def _fold(rel: str) -> str:
    """比較用の形。Unicode を NFC にそろえ、大文字・小文字を区別しない。Edit 規則と存在確認には元の綴りを使う。"""
    nfc = unicodedata.normalize("NFC", rel)
    return unicodedata.normalize("NFC", nfc.casefold())


def _load_edit_deny(root: Path) -> list[tuple[str, bool]]:
    """導入先が任意で置く拒否リストを読む。無ければ空。壊れていれば拒否する。項目は (小文字化した相対パス, フォルダか)。"""
    path = root / EDIT_DENY_REL
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        if os.path.lexists(
            path
        ):  # リンク切れの symlink など。存在するのに読めない一覧は壊れた一覧として扱う
            raise Refused(
                "拒否リスト（edit-deny.json）が存在しますが読めません（リンク切れの可能性）。"
            ) from None
        return []
    except OSError as error:
        raise Refused(f"拒否リスト（edit-deny.json）を読めません: {error}") from error
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as error:
        raise Refused(
            f"拒否リスト（edit-deny.json）が JSON として壊れています: {error}"
        ) from error
    if (
        not isinstance(data, dict)
        or set(data) != {"schema_version", "deny"}
        or type(data["schema_version"]) is not int
        or data["schema_version"] != EDIT_DENY_SCHEMA
        or not isinstance(data["deny"], list)
    ):
        raise Refused(
            '拒否リスト（edit-deny.json）が {"schema_version": 1, "deny": [...]} の形ではありません。'
        )
    items: list[tuple[str, bool]] = []
    for entry in data["deny"]:
        if not isinstance(entry, str):
            raise Refused("拒否リスト（edit-deny.json）の項目が文字列ではありません。")
        try:
            rel = _normalize_rel(entry, "拒否リストの項目", allow_folder_mark=True)
        except Refused as error:
            raise Refused(
                f"拒否リスト（edit-deny.json）の項目が不正です。{error}"
            ) from error
        is_folder = entry.endswith("/")
        if not is_folder and (root / rel).is_dir():
            raise Refused(
                f"拒否リストの項目 {entry!r} は既存のフォルダです。末尾に `/` を付けてください。"
            )
        items.append((_fold(rel), is_folder))
    return items


def _check_edit_target(root: Path, value) -> str:
    """単一の編集許可パスを検査し、検証済みの相対パスを返す。起動の直前にも同じ関数を呼ぶ。"""
    rel = _normalize_rel(value, "--edit-path")
    folded = _fold(rel)
    if folded == _fold(EDIT_DENY_REL):
        raise Refused("拒否リスト（edit-deny.json）自体は編集許可の対象にできません。")
    for item, is_folder in _load_edit_deny(root):
        if folded == item or (is_folder and folded.startswith(item + "/")):
            raise Refused(
                f"--edit-path が拒否リスト（edit-deny.json）の項目 {item!r} に当たります。"
            )
    current = root
    parts = rel.split("/")
    for index, part in enumerate(parts):
        current = current / part
        if _is_link(current):
            raise Refused("--edit-path の経路に symlink・junction があります。")
        if index < len(parts) - 1:
            if not current.is_dir():
                raise Refused("--edit-path の親ディレクトリが存在しません。")
        elif os.path.lexists(current) and not stat.S_ISREG(os.lstat(current).st_mode):
            raise Refused("--edit-path は通常のファイルだけ指定できます。")
    if not current.resolve().is_relative_to(root.resolve()):
        raise Refused("--edit-path が Git ルートの外に解決されました。")
    deny_file = root / EDIT_DENY_REL
    if (
        os.path.lexists(current)
        and deny_file.exists()
        and os.path.samefile(current, deny_file)
    ):
        raise Refused("拒否リスト（edit-deny.json）自体は編集許可の対象にできません。")
    return rel


def _usage_note(data: dict) -> str | None:
    """`claude -p` の JSON にある使用量を、課金区分ごとに1行へまとめる。`usage` が辞書でなければ None。"""
    usage = data.get("usage")
    if not isinstance(usage, dict):
        return None
    keys = (
        "input_tokens",
        "cache_creation_input_tokens",
        "cache_read_input_tokens",
        "output_tokens",
    )
    parts = [
        f"{key}={usage[key]}"
        for key in keys
        if isinstance(usage.get(key), int) and not isinstance(usage.get(key), bool)
    ]
    for key in ("num_turns", "total_cost_usd"):
        value = data.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            parts.append(f"{key}={value}")
    return "使用量: " + " ".join(parts) if parts else None


def _parse_claude(result: ChildResult, preflight: bool) -> Outcome:
    text = result.stdout.decode("utf-8", errors="replace")
    try:
        data = json.loads(text)
    except ValueError:
        return Outcome(False, "stdout が JSON として解析できない")
    if not isinstance(data, dict):
        return Outcome(False, "stdout が JSON オブジェクトではない")
    session_id = data.get("session_id")
    cli_id = session_id if isinstance(session_id, str) and session_id else None
    if data.get("is_error") is not False:
        return Outcome(False, "is_error が false ではない", cli_id)
    if "subtype" in data and data["subtype"] != "success":
        return Outcome(False, "subtype が success ではない", cli_id)
    if cli_id is None:
        return Outcome(False, "session_id がない", None)
    answer = data.get("result")
    if not isinstance(answer, str):
        return Outcome(False, "result が文字列ではない", cli_id)
    if preflight and not answer.strip():
        return Outcome(False, "プリフライトの回答が空", cli_id)
    # プリフライトには付けない（成功時の notes が履歴の結果文に入るため）。
    note = None if preflight else _usage_note(data)
    return Outcome(True, "", cli_id, answer, notes=[note] if note else [])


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
    outcome = _parse_claude(result, preflight)
    outcome.stderr_tail = tail
    if not outcome.ok or preflight:
        return outcome
    if outcome.cli_id != expected_id:
        outcome.ok, outcome.mismatch = (False, True)
        outcome.reason = "再開出力の session_id が保存済み ID と一致しない"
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
    argv = [exe, "-p", "--output-format", "json"]
    if preflight:
        argv += ["--permission-mode", "plan"]
    if session_id:
        argv += ["--resume", session_id]
    if preflight:
        return (argv, "--permission-mode plan")
    if edit_path:
        rule = f"Edit(/{edit_path})"
        argv += ["--allowedTools", rule]
        return (argv, f"--allowedTools {rule}")
    return (argv, "指定なし（既存設定）")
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
    shown = [EXE_NAMES["claude"], *argv[1:]]
    for index, value in enumerate(shown[:-1]):
        if value == "--output-last-message":
            shown[index + 1] = "<last-message-file>"
    return shown


def _validate_permissions(args):
    allow_values, path_values = (args.allow_edit or [], args.edit_path or [])
    if allow_values or path_values:
        if args.kind != "request":
            raise Refused(
                "--allow-edit と --edit-path は手動の --kind request でだけ使えます（自動返信には付けません）。"
            )
        if len(allow_values) > 1 or len(path_values) > 1:
            raise Refused(
                "--allow-edit と --edit-path は、それぞれ1回だけ指定できます。"
            )
        if len(allow_values) != len(path_values):
            raise Refused(
                "Claude Code への編集許可には --allow-edit（許可の原文）と --edit-path（単一パス）を組で指定します。"
            )
        if not allow_values[0].strip() or not path_values[0]:
            raise Refused(
                "--allow-edit にはユーザーが許可した発言の原文、--edit-path には単一のパスが必要です。"
            )
    args.allow_edit = allow_values[0] if allow_values else None
    args.edit_path = path_values[0] if path_values else None


def _transcript_root() -> Path:
    """正本の探索の根。CLAUDE_CONFIG_DIR、未設定なら ~/.claude。"""
    value = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(value) if value else Path.home() / ".claude"


def _transcript_identity(data: bytes) -> str | None:
    for record in records(data):
        value = record.get("sessionId")
        if isinstance(value, str):
            return value
    return None


def _find_transcript(root: Path, child_id: str) -> Transcript:
    """`<根>/projects/*/<子ID>.jsonl` を列挙して探す。プロジェクトフォルダは cwd から導かない。

    ドライブ文字の大小だけが違うフォルダが並存しうるので、候補は大小を区別せず全フォルダから集める。
    同じ ID のファイルが複数のフォルダにあれば重複として採用しない。
    """
    check_child_id(child_id)
    reasons: list[str] = []
    region = trusted_region(root, "projects", reasons)
    candidates: list[tuple[Path, Path]] = []
    if region is not None:
        name = f"{child_id}.jsonl"
        try:
            folders = sorted(region.iterdir(), key=lambda p: p.name.casefold())
        except OSError:
            raise TranscriptUnavailable("正本の置き場所を列挙できなかった") from None
        linked_folder = False
        for folder in folders:
            if _is_link(folder):
                linked_folder = True
                if os.path.lexists(folder / name):
                    reasons.append("候補がリンク経由のため除外した")
                continue
            if not folder.is_dir():
                continue
            file = folder / name
            if not os.path.lexists(file):
                continue
            if _is_link(file):
                reasons.append("候補がリンクのため除外した")
            elif file.is_file():
                candidates.append((file, region))
        if linked_folder and not candidates:
            reasons.append("リンクのフォルダは探索しない")
    elif not reasons:
        reasons.append("正本の置き場所が見つからない")
    return select_one(candidates, child_id, _transcript_identity, reasons)


class CLIAdapter:
    build_argv = staticmethod(_build_argv)
    evaluate = staticmethod(_evaluate)
    history_argv = staticmethod(_history_argv)
    validate_permissions = staticmethod(_validate_permissions)
    transcript_root = staticmethod(_transcript_root)
    find_transcript = staticmethod(_find_transcript)
