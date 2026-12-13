"""子セッションの正本生ログ（JSONL）の探索で、両 CLI が共有する部品。

例外の理由は固定の文言だけにする。正本の絶対パスや生ログの内容、OS のエラー文は含めない。
"""

from __future__ import annotations

import codecs
import json
import os
import re
import stat
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from ..common import ID_PATTERN
from ..fsutil import is_link

# 取り込む正本の上限。親のプロセスのメモリと、親ロックを持つ時間を守る安全弁（超えたら未取得にする）。
MAX_TRANSCRIPT_BYTES = 128 * 1024 * 1024
# ID の確認に使う先頭レコードの探索範囲。
IDENTITY_SCAN_LINES = 500
_CHUNK = 1 << 20
_RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{n}" for n in range(1, 10)),
    *(f"LPT{n}" for n in range(1, 10)),
}


class TranscriptUnavailable(Exception):
    """正本を安全に特定・取得できない。reason は notes にそのまま載せてよい固定の文言。"""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass
class Transcript:
    path: Path  # 申告パスとの照合にだけ使う。notes や履歴には出さない。
    data: bytes  # 最後の改行までの完全な JSONL レコード
    lines: int
    truncated: bool


def check_child_id(value) -> str:
    """K4。ASCII `[A-Za-z0-9-]{1,128}` で、Windows の予約名ではない。"""
    if (
        not isinstance(value, str)
        or not re.fullmatch(ID_PATTERN, value, re.ASCII)
        or value.upper() in _RESERVED
    ):
        raise TranscriptUnavailable("子 ID がバックアップに使える形式ではない")
    return value


def _after_read(path: Path) -> None:
    """読み終えてから再確認までの間に呼ぶ。試験で書込み中を再現するための差し替え点。"""


def read_stable(path: Path) -> bytes:
    """記述子で開き、読む前後のサイズと mtime が変わらない場合だけ内容を返す。"""
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        listed = os.lstat(path)
        fd = os.open(path, flags)
    except OSError:
        raise TranscriptUnavailable("正本を読み取れなかった") from None
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode):
            raise TranscriptUnavailable("正本が通常のファイルではない")
        if before.st_ino and listed.st_ino and not os.path.samestat(listed, before):
            raise TranscriptUnavailable("正本が確認中に差し替えられた")
        if before.st_size > MAX_TRANSCRIPT_BYTES:
            raise TranscriptUnavailable("正本がサイズの上限を超えている")
        chunks: list[bytes] = []
        total = 0
        while chunk := os.read(fd, _CHUNK):
            total += len(chunk)
            if total > MAX_TRANSCRIPT_BYTES:
                raise TranscriptUnavailable("正本がサイズの上限を超えている")
            chunks.append(chunk)
        _after_read(path)
        after = os.fstat(fd)
    except OSError:
        raise TranscriptUnavailable("正本を読み取れなかった") from None
    finally:
        os.close(fd)
    if (before.st_size, before.st_mtime_ns) != (
        after.st_size,
        after.st_mtime_ns,
    ) or total != before.st_size:
        raise TranscriptUnavailable("正本が書込み中のため取得しなかった")
    return b"".join(chunks)


def complete_records(raw: bytes) -> tuple[bytes, bool]:
    """最後の改行までを返す。末尾の不完全な行（最後の改行より後）は切り詰める。"""
    end = raw.rfind(b"\n") + 1
    return raw[:end], end != len(raw)


def check_utf8(data: bytes) -> None:
    decoder = codecs.getincrementaldecoder("utf-8")()
    try:
        for start in range(0, len(data), _CHUNK):
            decoder.decode(data[start : start + _CHUNK])
        decoder.decode(b"", final=True)
    except UnicodeDecodeError:
        raise TranscriptUnavailable("正本が UTF-8 として読めない") from None


def records(data: bytes, limit: int = IDENTITY_SCAN_LINES) -> Iterator[dict]:
    """先頭から limit 行までの、JSON オブジェクトとして読める行。"""
    for line in data.split(b"\n", limit)[:limit]:
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict):
            yield value


def trusted_region(root: Path, name: str, reasons: list[str]) -> Path | None:
    """信頼領域のフォルダ。無ければ None。リンクは探索しない。"""
    region = root / name
    if not os.path.lexists(region):
        return None
    if is_link(region):
        reasons.append("信頼領域のフォルダがリンクのため探索しない")
        return None
    return region if region.is_dir() else None


def ensure_inside(region: Path, path: Path) -> None:
    try:
        inside = path.resolve().is_relative_to(region.resolve())
    except (OSError, RuntimeError):
        inside = False
    if not inside:
        raise TranscriptUnavailable("正本が信頼領域の外に解決された")


def select_one(
    candidates: list[tuple[Path, Path]],
    child_id: str,
    identify: Callable[[bytes], str | None],
    reasons: list[str],
) -> Transcript:
    """リンクなどを除いた候補（ファイル, 属する信頼領域）から1件だけ採用する。複数なら重複として全件を除外する。"""
    if len(candidates) > 1:
        raise TranscriptUnavailable("同じ ID の候補が複数ある（重複）ため採用しない")
    if not candidates:
        raise TranscriptUnavailable(
            "; ".join(dict.fromkeys(reasons)) or "候補が見つからない"
        )
    path, region = candidates[0]
    ensure_inside(region, path)
    data, truncated = complete_records(read_stable(path))
    if not data:
        raise TranscriptUnavailable("完全な行がない")
    check_utf8(data)
    found = identify(data)
    if found is None:
        raise TranscriptUnavailable("内容から子 ID を確認できない")
    if found != child_id:
        raise TranscriptUnavailable("内容の子 ID が別のセッションのものである")
    return Transcript(path, data, data.count(b"\n"), truncated)
