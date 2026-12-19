from __future__ import annotations

import datetime as dt
import os
import re
from dataclasses import dataclass, field

TOPIC_PATTERN = r"[a-z0-9][a-z0-9-]{0,63}"
ID_PATTERN = r"[A-Za-z0-9-]{1,128}"

AGENT_TYPES = {
    "codex": "codex-cli",
    "claude": "claude-code-cli",
    "antigravity": "antigravity-cli",
}
TARGET_OF = {"codex": "claude", "claude": "codex"}
EXE_NAMES = {"codex": "codex", "claude": "claude", "antigravity": "agy"}

FIVE_ITEMS = (
    "期待するゴール",
    "許可する作業",
    "実行してはいけない作業",
    "必要なコンテキスト",
    "完了条件",
)
UNKNOWN_VALUES = {"未確認", "unknown", "n/a", "none", "null", "-"}

KIND_PREFLIGHT = "プリフライト"
KIND_MAIN = "本題"
KIND_MANUAL = "後続（手動）"
KIND_AUTO = "後続（自動）"

MARK_PENDING = "[送信中]"
MARK_HALT = "[停止]"
MARK_MISMATCH = "[ID不一致]"
MARK_UNCONFIRMED = "[ID未確認]"

PREFLIGHT_PROMPT = (
    "これは接続確認です。次の3行だけを回答してください。"
    "実セッション ID・ログのパス・作業ディレクトリを確認するために必要な、読み取り専用のコマンド"
    "（環境変数の参照やセッションログの場所の確認など）は実行してかまいません。"
    "ファイルの編集や、それ以外のコマンドは実行しないでください。"
    "確認しても分からない項目は「未確認」と書き、推測しないでください。"
    "サブエージェントの起動や別のエージェントへの依頼はしないでください。\n"
    "session_id: <あなたの実セッション ID>\n"
    "log_path: <実セッションログのパス>\n"
    "cwd: <現在の作業ディレクトリ>\n"
)

TRAILER = (
    "\n\n---\n"
    "（依頼元からの共通事項）\n"
    "- あなたはこの依頼を受けたメインエージェントです。サブエージェントの起動や別のエージェントへの再委譲、"
    "agent-dispatch の使用はしないでください。\n"
    "- 最終回答の末尾に、実セッション ID と実セッションログのパスを書いてください。"
    "分からない値は「未確認」と書き、推測しないでください。\n"
)


class Refused(Exception):
    """起動・送信の前に拒否した。子へは何も送っていない。"""


class SaveFailedAfterSend(Exception):
    """送信後に履歴の保存に失敗した。自動再送はしない。"""

    def __init__(self, outcome: Outcome, error: OSError):
        super().__init__(str(error))
        self.outcome = outcome
        self.error = error


@dataclass
class Outcome:
    ok: bool
    reason: str = ""
    cli_id: str | None = None
    answer: str = ""
    mismatch: bool = False
    unconfirmed: bool = False
    stderr_tail: str = ""
    notes: list[str] = field(default_factory=list)
    log_path: str | None = None


def _validate_topic(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(TOPIC_PATTERN, value):
        raise Refused("テーマキーは [a-z0-9][a-z0-9-]{0,63} に一致する値だけ使えます。")
    return value


def _validate_id(value: str, label: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(ID_PATTERN, value):
        raise Refused(f"{label}は [A-Za-z0-9-]{{1,128}} に一致する値だけ使えます。")
    return value


def _now() -> dt.datetime:
    return dt.datetime.now().astimezone()


def _iso(moment: dt.datetime) -> str:
    return moment.isoformat(timespec="seconds")


def _norm_path(value: str) -> str:
    text = value.strip()
    text = text.removeprefix("\\\\?\\")
    if os.name == "nt":
        match = re.match(r"^/([A-Za-z])/(.*)$", text)
        if match:
            text = f"{match.group(1)}:/{match.group(2)}"
    try:
        text = os.path.realpath(text)
    except (OSError, ValueError):
        pass
    return os.path.normcase(os.path.normpath(text))


def _parse_preflight_answer(text: str) -> dict:
    values = {}
    for key in ("session_id", "log_path", "cwd"):
        match = re.search(rf"(?im)^[\s>*\-]*[`*]*{key}[`*]*\s*[:：]\s*(.+?)\s*$", text)
        value = match.group(1).strip().strip("`*\"'").strip() if match else None
        if value is not None and (
            value == ""
            or value.lower() in UNKNOWN_VALUES
            or value.startswith("未確認")
            or (value.startswith("<") and value.endswith(">"))
        ):
            value = None
        values[key] = value
    return values
