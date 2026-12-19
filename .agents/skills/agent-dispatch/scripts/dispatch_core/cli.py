from __future__ import annotations

import argparse
import contextlib
import io
import json
import sys
from pathlib import Path

from .common import AGENT_TYPES, Refused, _now
from .registry import cmd_detect
from .history import _git_root
from .service import cmd_send


def _result(ok: bool, status: str, sent, message: str, **extra) -> dict:
    return {"ok": ok, "status": status, "sent": sent, "message": message, **extra}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dispatch.py", description="異種 CLI への依頼ランナー"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    detect = sub.add_parser("detect", help="CLI の実行ファイルと版を確認する")
    detect.add_argument("--caller", required=True, choices=sorted(AGENT_TYPES))
    detect.add_argument(
        "--target",
        choices=sorted(AGENT_TYPES),
        help="依頼先（省略時は codex/claude 間の異種側。Antigravity が親のときは必須）",
    )
    send = sub.add_parser("send", help="テーマへ依頼を送る")
    send.add_argument(
        "--caller", required=True, choices=sorted(AGENT_TYPES), help="親の種別"
    )
    send.add_argument(
        "--target", choices=sorted(AGENT_TYPES), help="依頼先（省略時は親と異なる側）"
    )
    send.add_argument("--topic", required=True, help="テーマキー")
    send.add_argument("--parent-id", help="親の実セッション ID（履歴案内の現在 ID）")
    send.add_argument(
        "--parent-id-from-env",
        action="store_true",
        help="現在 ID と分かる場合だけ、環境変数（CODEX_THREAD_ID / CLAUDE_CODE_SESSION_ID / ANTIGRAVITY_CONVERSATION_ID）から取る",
    )
    send.add_argument(
        "--request-file", required=True, help="依頼文の UTF-8 ファイル（- で標準入力）"
    )
    send.add_argument(
        "--kind",
        choices=("request", "auto"),
        default="request",
        help="request: ユーザー発言を起点とする本題・手動の後続 / auto: 自動返信",
    )
    send.add_argument(
        "--allow-edit",
        action="append",
        help="子に編集を許可するユーザー発言の原文。Codex・Antigravity はワークスペース書込み、Claude Code は --edit-path と組で使う",
    )
    send.add_argument(
        "--edit-path",
        action="append",
        help="Claude Code の子に編集を許可する単一ファイルの Git ルートからの相対パス（--allow-edit と組。手動 request の当該送信だけ）",
    )
    send.add_argument(
        "--extra-permission", help="自動返信の追加2往復を許可するユーザー発言の原文"
    )
    send.add_argument(
        "--ack-unconfirmed-id",
        action="store_true",
        help="直前の ID 未確認をユーザーに示した",
    )
    send.add_argument("--timeout", type=float, default=900.0, help="子の実行の制限秒数")
    send.add_argument(
        "--lock-timeout",
        type=float,
        default=60.0,
        help="親 ID 単位のロックを待つ秒数（同じ親の別テーマの送信も待つ）",
    )
    send.add_argument("--candidate-id", required=True, help="detect で選択した候補 ID")
    return parser


def run(argv: list[str], cwd: Path | None = None, now=None) -> tuple[int, dict]:
    captured = io.StringIO()
    try:
        with contextlib.redirect_stderr(captured):
            args = _parser().parse_args(argv)
    except SystemExit as error:
        if error.code in (0, None):  # --help
            return 0, _result(True, "help", False, captured.getvalue())
        lines = captured.getvalue().strip().splitlines()
        return 2, _result(
            False, "refused", False, "引数が不正です。" + (lines[-1] if lines else "")
        )
    try:
        if args.command == "detect":
            return 0, cmd_detect(args, _git_root(Path(cwd) if cwd else Path.cwd()))
        return cmd_send(args, Path(cwd) if cwd else Path.cwd(), now or _now, _result)
    except Refused as refusal:
        return 2, _result(
            False, "refused", False, f"{refusal}（子には何も送っていません）"
        )


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    code, result = run(sys.argv[1:])
    print(json.dumps(result, ensure_ascii=False, indent=2))
    sys.exit(code)
