from __future__ import annotations

from pathlib import Path
from typing import Protocol

from ..common import Outcome, Refused
from ..process import ChildResult
from .transcripts import Transcript


class Adapter(Protocol):
    def validate_permissions(self, args) -> None: ...
    def build_argv(
        self,
        exe: str,
        session_id: str | None,
        preflight: bool,
        edit: bool,
        last_message: Path,
        edit_path: str | None = None,
    ) -> tuple[list[str], str]: ...
    def evaluate(
        self,
        result: ChildResult,
        last_message: Path,
        preflight: bool,
        expected_id: str | None,
    ) -> Outcome: ...
    def history_argv(self, argv: list[str]) -> list[str]: ...
    def transcript_root(self) -> Path: ...
    def find_transcript(self, root: Path, child_id: str) -> Transcript: ...


class StdinAdapter(Protocol):
    def format_stdin(self, prompt: str) -> bytes: ...


def format_stdin(adapter: Adapter, prompt: str) -> bytes:
    formatter = getattr(adapter, "format_stdin", None)
    if callable(formatter):
        return formatter(prompt)
    return prompt.encode("utf-8")


def validate_workspace_edit_permissions(args) -> None:
    """Codex・Antigravity 共通のワークスペース編集権限検証契約。"""
    allow_values, path_values = (args.allow_edit or [], args.edit_path or [])
    if path_values:
        raise Refused("--edit-path は依頼先が Claude Code のときだけ使えます。")
    if allow_values and args.kind != "request":
        raise Refused(
            "--allow-edit は手動の --kind request でだけ使えます（自動返信には付けません）。"
        )
    args.allow_edit = allow_values[-1] if allow_values else None
    if args.allow_edit is not None and (not args.allow_edit.strip()):
        raise Refused("--allow-edit にはユーザーが許可した発言の原文が必要です。")
