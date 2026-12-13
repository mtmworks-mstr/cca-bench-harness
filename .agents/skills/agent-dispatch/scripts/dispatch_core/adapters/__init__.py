from __future__ import annotations

from pathlib import Path
from typing import Protocol

from ..common import Outcome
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
