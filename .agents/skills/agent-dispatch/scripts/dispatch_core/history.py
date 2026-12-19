from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

from .common import AGENT_TYPES, TARGET_OF, TOPIC_PATTERN, Refused, _iso
from .fsutil import is_link

FM_KEYS = (
    "schema_version",
    "caller_agent_type",
    "caller_session_id",
    "topic_key",
    "target_agent_type",
    "target_session_id",
    "target_session_log_path",
    "candidate_id",
    "request_number",
    "auto_replies_used",
    "auto_replies_allowed",
    "updated_at",
)
INT_KEYS = (
    "schema_version",
    "request_number",
    "auto_replies_used",
    "auto_replies_allowed",
)


def _git(root: Path, *git_args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(root), *git_args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
    )


def _git_root(cwd: Path) -> Path:
    try:
        result = _git(cwd, "rev-parse", "--show-toplevel")
    except OSError as error:
        raise Refused(f"git を実行できません: {error}") from error
    if result.returncode != 0:
        raise Refused("作業フォルダが Git checkout ではありません。")
    return Path(result.stdout.decode("utf-8", errors="replace").strip()).resolve()


def _state_base(root: Path) -> Path:
    return root / ".harness/state" / "skills" / "agent-dispatch"


def _ensure_inside(base: Path, path: Path) -> None:
    if not path.resolve().is_relative_to(base.resolve()):
        raise Refused("保存先が agent-dispatch の状態フォルダの外に解決されました。")


def _ensure_git_ignored(root: Path, path: Path) -> None:
    result = _git(root, "check-ignore", "-q", "--", str(path))
    if result.returncode == 0:
        return
    if result.returncode == 1:
        raise Refused(
            "保存先が Git 管理外ではありません（.harness/state/skills/.gitignore を確認）。"
        )
    raise Refused("保存先が Git 管理外か確認できません。")


def parent_lock_path(base: Path, parent_id: str) -> Path:
    """親 ID 単位のロックファイル。親の種別・月・依頼先に依存しない。"""
    return base / ".locks" / f"{parent_id}.lock"


def _ensure_lock_safe(root: Path, base: Path, lock_path: Path) -> None:
    """ロックを作る前に、保存基点とロックが Git ルートの状態フォルダ内かつ Git 管理外か確かめる。"""
    expected = root.resolve() / ".harness/state" / "skills" / "agent-dispatch"
    if base.resolve() != expected:
        raise Refused("保存基点が agent-dispatch の状態フォルダの外に解決されました。")
    _ensure_inside(base, lock_path)
    _ensure_git_ignored(root, lock_path)


class ParentScan:
    """同じ親 ID の履歴の探索結果。month は (年, 月) の文字列、existing は今回のテーマの既存履歴。"""

    def __init__(self, month: tuple[str, str] | None, existing: Path | None):
        self.month = month
        self.existing = existing


def scan_parent(
    base: Path, caller: str, parent_id: str, topic: str, target: str
) -> ParentScan:
    """親ロックの下で、全月・全依頼先の履歴を列挙して照合する。

    対象は base/YYYY/MM/<親ID>/<codex|claude|antigravity>/<適合テーマ>.md だけ。requests/・.locks/・旧配置は見ない。
    読めない・照合できない履歴は読み飛ばさず拒否する。
    """
    candidates: list[tuple[Path, str, str, str, str]] = []
    try:
        years = sorted(base.iterdir()) if base.is_dir() else []
        for year in years:
            if not (re.fullmatch(r"\d{4}", year.name) and year.is_dir()):
                continue
            for month in sorted(year.iterdir()):
                if not (
                    re.fullmatch(r"(0[1-9]|1[0-2])", month.name) and month.is_dir()
                ):
                    continue
                for dir_target in sorted(AGENT_TYPES):
                    folder = month / parent_id / dir_target
                    if not folder.is_dir():
                        continue
                    for path in sorted(folder.glob("*.md")):
                        if re.fullmatch(TOPIC_PATTERN, path.stem) and path.is_file():
                            candidates.append(
                                (path, year.name, month.name, dir_target, path.stem)
                            )
    except OSError as error:
        raise Refused(f"親の履歴を探索できないため停止しました: {error}") from error
    for path, _year, _month, dir_target, stem in candidates:
        _ensure_inside(base, path)
        try:
            fm, _blocks = parse_state(path.read_bytes().decode("utf-8"))
        except (OSError, UnicodeDecodeError, ValueError, Refused) as error:
            raise Refused(f"親の履歴を読めないため停止しました: {error}") from error
        if fm["caller_agent_type"] != AGENT_TYPES[caller]:
            raise Refused(
                "同じ親 ID の履歴に、別の親の種別（caller）の記録があります。手動で確認してください。"
            )
        if (
            fm["caller_session_id"] != parent_id
            or fm["topic_key"] != stem
            or fm["target_agent_type"] != AGENT_TYPES[dir_target]
        ):
            raise Refused(
                "履歴の配置（親・テーマ・依頼先）と保存内容が一致しません。手動で確認してください。"
            )
    months = {(year, month) for _p, year, month, _t, _s in candidates}
    if len(months) > 1:
        raise Refused("同じ親の履歴が複数の月に存在します。手動で確認してください。")
    same_topic = [c for c in candidates if c[4] == topic]
    if len(same_topic) > 1:
        raise Refused(
            "同じテーマの履歴が複数あります（依頼先の違いを含む）。手動で確認してください。"
        )
    if same_topic and same_topic[0][3] != target:
        raise Refused(
            "同じテーマの既存の履歴の依頼先が、今回の指定と異なります。手動で確認してください。"
        )
    return ParentScan(
        next(iter(months)) if months else None,
        same_topic[0][0] if same_topic else None,
    )


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    """同じフォルダの一時ファイルへ書き、置換する。失敗時は元のファイルを残す。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temp_name)
        raise


def _atomic_write(path: Path, text: str) -> None:
    _atomic_write_bytes(path, text.encode("utf-8"))


BACKUP_DIR = "backups"


def backup_path(state_path: Path, child_id: str) -> Path:
    """子の生ログのバックアップ。履歴と同じ依頼先フォルダの backups/<子ID>.jsonl。

    scan_parent は依頼先フォルダ直下の *.md だけを見るので、探索・拒否に影響しない。
    """
    return state_path.parent / BACKUP_DIR / f"{child_id}.jsonl"


def save_backup(
    root: Path, base: Path, state_path: Path, child_id: str, data: bytes
) -> None:
    """親ロックの下で呼ぶ。保存先が状態フォルダの中の Git 管理外で、リンクでないと確かめてから原子置換する。"""
    target = backup_path(state_path, child_id)
    if is_link(target.parent) or is_link(target):
        raise Refused("バックアップの保存先がリンクです。")
    _ensure_inside(base, target)
    _ensure_git_ignored(root, target)
    _atomic_write_bytes(target, data)


def _try_lock(stream) -> None:
    stream.seek(0)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(stream) -> None:
    stream.seek(0)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


@contextlib.contextmanager
def parent_lock(lock_path: Path, timeout: float):
    """親 ID 単位の排他ロック。OS のファイルロックなので、異常終了しても残らない。"""
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        stream = open(lock_path, "a+b")  # noqa: SIM115 - close after unlocking, preserving the open error boundary
    except OSError as error:
        raise Refused(f"ロックファイルを作れません: {error}") from error
    locked = False
    try:
        deadline = time.monotonic() + timeout
        while True:
            try:
                _try_lock(stream)
                locked = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise Refused(
                        "同じ親の別の送信が進行中です。完了後にやり直してください。"
                    ) from None
                time.sleep(0.05)
        yield
    finally:
        if locked:
            with contextlib.suppress(OSError):
                _unlock(stream)
        stream.close()


def _fm_value(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, int):
        return str(value)
    if re.fullmatch(r"[A-Za-z0-9-]+", value) and value != "null":
        return value
    return json.dumps(value, ensure_ascii=False)


def render_state(fm: dict, blocks: list[str]) -> str:
    head = "\n".join(f"{key}: {_fm_value(fm.get(key))}" for key in FM_KEYS)
    return f"---\n{head}\n---\n\n" + "\n".join(blocks)


def parse_state(text: str) -> tuple[dict, list[str]]:
    if not text.startswith("---\n"):
        raise Refused("履歴の front matter を読めません。")
    end = text.find("\n---\n", 3)
    if end < 0:
        raise Refused("履歴の front matter が閉じていません。")
    fm: dict = {}
    for line in text[4:end].split("\n"):
        key, sep, raw = line.partition(": ")
        if not sep:
            continue
        raw = raw.strip()
        if raw == "null":
            fm[key] = None
        elif raw.startswith('"'):
            fm[key] = json.loads(raw)
        elif key in INT_KEYS and re.fullmatch(r"-?\d+", raw):
            fm[key] = int(raw)
        else:
            fm[key] = raw
    fm.setdefault("candidate_id", None)  # 旧履歴は手動依頼でのみ更新する
    missing = [key for key in FM_KEYS if key not in fm]
    if (
        missing
        or fm.get("schema_version") != 1
        or any(not isinstance(fm[k], int) for k in INT_KEYS)
    ):
        raise Refused("履歴の front matter が想定の形式ではありません。")
    return fm, _split_turns(text[end + 5 :].lstrip("\n"))


def _one_line(text: str) -> str:
    return re.sub(r"\s+", " ", str(text)).strip()


def _fence(text: str) -> str:
    longest = max((len(m.group(0)) for m in re.finditer(r"~+", text)), default=0)
    return "~" * max(3, longest + 1)


def render_turn(number: int, turn: dict) -> str:
    lines = [
        f"## ターン {number}",
        f"- 実行日時: {turn['at']}",
        f"- 区分: {turn['kind']}",
        f"- 依頼番号: {turn['req']}",
        f"- 子 ID: {turn['child'] or '未確認'}",
        f"- 権限指定: {_one_line(turn['perm'])}",
    ]
    if turn.get("argv"):
        lines.append(f"- 実行引数: {json.dumps(turn['argv'], ensure_ascii=False)}")
    for label, key in (("送信内容", "sent"), ("最終回答", "answer")):
        text = turn[key]
        fence = _fence(text)
        lines += [f"- {label}:", f"{fence}text", text, fence]
    lines.append(f"- 結果: {_one_line(turn['result'])}")
    return "\n".join(lines) + "\n"


def _scan_turns(body: str) -> list[dict]:
    """コードフェンスの外にある `## ターン N` と、そのターンの区分・結果の行を拾う。"""
    turns: list[dict] = []
    fence = None
    for index, line in enumerate(body.split("\n")):
        if fence is not None:
            if line.rstrip() == fence:
                fence = None
            continue
        opening = re.match(r"^(~{3,})", line)
        if opening:
            fence = opening.group(1)
            continue
        heading = re.match(r"^## ターン (\d+)$", line)
        if heading:
            turns.append(
                {
                    "n": int(heading.group(1)),
                    "start": index,
                    "kind": None,
                    "result": None,
                }
            )
            continue
        if turns:
            kind = re.match(r"^- 区分: (.*)$", line)
            result = re.match(r"^- 結果: (.*)$", line)
            if kind:
                turns[-1]["kind"] = kind.group(1)
            if result:
                turns[-1]["result"] = result.group(1)
    return turns


def _split_turns(body: str) -> list[str]:
    turns = _scan_turns(body)
    lines = body.split("\n")
    blocks = []
    for position, turn in enumerate(turns):
        stop = turns[position + 1]["start"] if position + 1 < len(turns) else len(lines)
        blocks.append("\n".join(lines[turn["start"] : stop]).rstrip("\n") + "\n")
    return blocks


def _last_turn(blocks: list[str]) -> dict | None:
    turns = _scan_turns("\n".join(blocks))
    return turns[-1] if turns else None


class ThemeStore:
    def __init__(self, args, root: Path, path: Path, exe: str, now):
        self.args = args
        self.root = root
        self.path = path
        self.exe = exe
        self.now = now
        self.caller = args.caller
        target = args.target or TARGET_OF.get(args.caller)
        if not target:
            raise Refused(
                f"{args.caller} が親のときは --target で依頼先を指定してください。"
            )
        self.target = target
        self.fm: dict = {}
        self.blocks: list[str] = []

    def _save(self) -> None:
        self.fm["updated_at"] = _iso(self.now())
        _atomic_write(self.path, render_state(self.fm, self.blocks))

    def save_before_send(self) -> None:
        try:
            self._save()
        except OSError as error:
            raise Refused(
                f"履歴を保存できないため送信しませんでした: {error}"
            ) from error

    def new_state(self) -> None:
        self.fm = {
            "schema_version": 1,
            "caller_agent_type": AGENT_TYPES[self.caller],
            "caller_session_id": self.args.parent_id,
            "topic_key": self.args.topic,
            "target_agent_type": AGENT_TYPES[self.target],
            "target_session_id": None,
            "target_session_log_path": None,
            "candidate_id": None,
            "request_number": 0,
            "auto_replies_used": 0,
            "auto_replies_allowed": 2,
            "updated_at": _iso(self.now()),
        }
        self.blocks = []

    def load_state(self) -> None:
        try:
            fm, blocks = parse_state(self.path.read_bytes().decode("utf-8"))
        except (OSError, UnicodeDecodeError, ValueError) as error:
            raise Refused(f"既存の履歴を読めません: {error}") from error
        expected = {
            "caller_agent_type": AGENT_TYPES[self.caller],
            "caller_session_id": self.args.parent_id,
            "topic_key": self.args.topic,
            "target_agent_type": AGENT_TYPES[self.target],
        }
        if any(fm.get(key) != value for key, value in expected.items()):
            raise Refused("既存の履歴の親・テーマ・依頼先が今回の指定と一致しません。")
        self.fm, self.blocks = fm, blocks
