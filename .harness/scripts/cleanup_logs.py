"""Delete old log / runtime-state units under .harness according to [cleanup] in cleanup.toml.

Hook mode (--hook): no stdout, always exit 0, one stderr line only when something was deleted or failed.
Manual mode: prints a summary per target to stdout; --dry-run lists candidates without deleting.
The specification lives in .harness/docs/operations/log-cleanup.md (decisions K1-K21 of the plan).
"""
from __future__ import annotations

import argparse
import contextlib
import fnmatch
import importlib.util
import io
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

SCRIPT_ROOT = Path(__file__).resolve().parents[2]
HARNESS = SCRIPT_ROOT / ".harness/scripts/harness.py"

RESULTS_DIR = ".harness/.harness-results"
MARKER_NAME = ".cleanup-last-run.json"
LOCK_NAME = ".cleanup-lock"
ENVIRONMENTS = ("claude", "codex", "antigravity")
ATTEMPT_INTERVAL_SECONDS = 3600
REPARSE_POINT = 0x400

# K15: never deleted whatever the config says (root-relative POSIX paths, names).
PROTECTED_PATHS = (
    ".harness/state/memory/long-term",
    ".harness/state/memory/sessions",
    ".harness/state/skills/repository-memory",
)
PROTECTED_NAMES = ("agents.json", ".gitignore", "README.md")
PROTECTED_NAME_PATTERN = ".cleanup-*"

DEFAULT_DAYS = 30
DEFAULT_INTERVAL_HOURS = 24
DEFAULT_TIME_BUDGET = 4
GIT_TIMEOUT_SECONDS = 5  # shorter than the Hook timeout (10 s); a timeout is handled like any git failure (fail closed)


def _monotonic() -> float:
    return time.monotonic()


def _now() -> float:
    return time.time()


# ---------------------------------------------------------------- file helpers


def is_link_stat(st: os.stat_result) -> bool:
    """symlink or reparse point (junction etc.)."""
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & REPARSE_POINT)


def entry_is_link(entry: os.DirEntry) -> bool:
    """True for links and for entries that cannot be inspected (treated as links)."""
    try:
        if entry.is_symlink():
            return True
        return is_link_stat(entry.stat(follow_symlinks=False))
    except OSError:
        return True


def path_is_link(path: Path) -> bool:
    try:
        return is_link_stat(os.lstat(path))
    except FileNotFoundError:
        return False
    except OSError:
        return True


def chain_link(root: Path, base: Path) -> Path | None:
    """First link between root (exclusive) and base (inclusive); None if there is none or base is missing."""
    cur = root
    for part in base.relative_to(root).parts:
        cur = cur / part
        try:
            st = os.lstat(cur)
        except FileNotFoundError:
            return None
        except OSError:
            return cur
        if is_link_stat(st):
            return cur
    return None


def is_inside(path: Path, parent: Path) -> bool:
    try:
        return path == parent or path.is_relative_to(parent)
    except ValueError:
        return False


def rel_posix(root: Path, path: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def _case(value: str) -> str:
    return value.casefold() if os.name == "nt" else value


def protected_name(name: str) -> bool:
    """K15 (b): compared case-insensitively on Windows, like the file system."""
    key = _case(name)
    return key in {_case(n) for n in PROTECTED_NAMES} or fnmatch.fnmatchcase(key, _case(PROTECTED_NAME_PATTERN))


def fixed_protected(rel: str) -> bool:
    """K15 (a): the unit is, is inside, or contains a protected path."""
    r = _case(rel)
    for item in PROTECTED_PATHS:
        item = _case(item)
        if r == item or r.startswith(item + "/") or item.startswith(r + "/"):
            return True
    return False


def remove_file(path: Path) -> None:
    """Delete a file; a read-only file gets one chmod and one retry. FileNotFoundError is ignored."""
    try:
        os.unlink(path)
        return
    except FileNotFoundError:
        return
    except PermissionError:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    try:
        os.unlink(path)
    except FileNotFoundError:
        return


# ---------------------------------------------------------------------- locks


def _try_lock(stream) -> None:
    """Same non-blocking 1-byte lock as dispatch_core/history.py."""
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


def try_lock_file(path: Path):
    """Open like the existing implementations ('a+b') and take the lock without blocking; None if not possible."""
    try:
        stream = open(path, "a+b")
    except OSError:
        return None
    try:
        _try_lock(stream)
    except OSError:
        stream.close()
        return None
    return stream


def release_lock(stream) -> None:
    with contextlib.suppress(OSError):
        _unlock(stream)
    with contextlib.suppress(OSError):
        stream.close()


# --------------------------------------------------------------------- marker


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


def _parse_iso(value: Any) -> float | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def read_marker(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_marker(path: Path, data: dict[str, Any]) -> None:
    """Atomic replace through a temporary file in the same folder."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".cleanup-tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(temp)


# ----------------------------------------------------------------- data types


@dataclass
class TreeScan:
    mtime: float | None = None
    links: list[Path] = field(default_factory=list)
    aborted: bool = False  # the time budget ran out: mtime is incomplete, so the unit must not be deleted


@dataclass
class Unit:
    kind: str  # "file" | "dir" | "group"
    path: Path  # the file/folder, or the folder holding a group
    name: str
    key: str | None = None
    files: list[Path] = field(default_factory=list)  # group members
    mtime: float = 0.0
    scan: TreeScan | None = None
    links: list[Path] = field(default_factory=list)  # links found directly (group members)


@dataclass
class TargetResult:
    name: str
    units: int = 0
    expired: int = 0
    deleted: int = 0
    skipped: int = 0
    candidates: list[str] = field(default_factory=list)
    candidate_units: int = 0
    deleted_paths: list[str] = field(default_factory=list)
    skips: list[tuple[str, str]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    truncated: bool = False
    disabled: bool = False

    def skip(self, rel: str, reason: str) -> None:
        self.skipped += 1
        self.skips.append((rel, reason))


@dataclass
class Context:
    root: Path
    now: float
    deadline: float | None
    dry_run: bool

    def timed_out(self) -> bool:
        return self.deadline is not None and _monotonic() >= self.deadline

    def git_timeout(self) -> float:
        """git must not outlive the time budget: min(fixed limit, remaining budget), but at least 0.5 s."""
        if self.deadline is None:
            return float(GIT_TIMEOUT_SECONDS)
        return min(float(GIT_TIMEOUT_SECONDS), max(0.5, self.deadline - _monotonic()))


@dataclass
class RunSummary:
    results: list[TargetResult] = field(default_factory=list)
    truncated: bool = False
    next_cursor: int = 0

    @property
    def deleted(self) -> int:
        return sum(r.deleted for r in self.results)

    @property
    def skipped(self) -> int:
        return sum(r.skipped for r in self.results)

    @property
    def errors(self) -> list[str]:
        return [e for r in self.results for e in r.errors]


class Tracked:
    """Git-tracked files (root-relative POSIX) and their ancestor folders."""

    def __init__(self, paths: list[str]):
        self.files = {_case(p) for p in paths}
        self.dirs: set[str] = set()
        for p in paths:
            parts = p.split("/")
            for i in range(1, len(parts)):
                self.dirs.add(_case("/".join(parts[:i])))

    def contains_file(self, rel: str) -> bool:
        return _case(rel) in self.files

    def contains_any(self, rel: str) -> bool:
        key = _case(rel)
        return key in self.files or key in self.dirs


def load_tracked(
    root: Path, rel_base: str, timeout: float = GIT_TIMEOUT_SECONDS
) -> tuple[Tracked | None, str | None]:
    """`git ls-files -z -- <path>`, once per target. (None, message) when git cannot answer (the unit is not deleted)."""
    try:
        result = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z", "--", rel_base],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return None, f"git ls-files が {timeout:g} 秒でタイムアウトしました"
    except OSError as error:
        return None, f"git を実行できません: {error}"
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", errors="replace").strip().splitlines()
        return None, "git ls-files に失敗しました" + (f": {detail[-1]}" if detail else "")
    # surrogateescape: a non-UTF-8 file name decodes to the same str that os.scandir yields on POSIX.
    names = [n for n in result.stdout.decode("utf-8", errors="surrogateescape").split("\0") if n]
    return Tracked(names), None


# ----------------------------------------------------------------- tree scan


def scan_tree(path: Path, stop: Callable[[], bool] | None = None) -> TreeScan:
    """Newest file mtime under path; links (not followed) and uninspectable entries are recorded.

    When `stop()` turns true the scan ends early and `aborted` is set (the result must not be used to delete).
    """
    scan = TreeScan()
    stack = [path]
    while stack:
        cur = stack.pop()
        try:
            iterator = os.scandir(cur)
        except OSError:
            scan.links.append(cur)
            continue
        with iterator:
            for entry in iterator:
                if stop is not None and stop():
                    scan.aborted = True
                    return scan
                p = Path(entry.path)
                if entry_is_link(entry):
                    scan.links.append(p)
                    continue
                try:
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(p)
                        continue
                    mtime = entry.stat(follow_symlinks=False).st_mtime
                except OSError:
                    scan.links.append(p)
                    continue
                if scan.mtime is None or mtime > scan.mtime:
                    scan.mtime = mtime
    return scan


# ------------------------------------------------------------ unit enumeration


def expand_pattern(
    directory: Path,
    parts: list[str],
    skips: list[tuple[Path, str]],
    stop: Callable[[], bool] | None = None,
) -> Iterator[tuple[Path, bool, float]]:
    """Expand `/`-separated fnmatch parts; links on the way are skipped (K20). Yields (path, is_dir, mtime).

    Ends early when `stop()` is true (the caller checks the budget afterwards and treats the run as truncated).
    """
    part, rest = parts[0], parts[1:]
    try:
        with os.scandir(directory) as iterator:
            entries = sorted(iterator, key=lambda e: e.name)
    except OSError:
        return
    for entry in entries:
        if stop is not None and stop():
            return
        if not fnmatch.fnmatchcase(entry.name, part):
            continue
        path = Path(entry.path)
        if entry_is_link(entry):
            skips.append((path, "リンクのため走査しません"))
            continue
        try:
            st = entry.stat(follow_symlinks=False)
        except OSError:
            skips.append((path, "検査できないため走査しません"))
            continue
        is_dir = stat.S_ISDIR(st.st_mode)
        if not rest:
            yield path, is_dir, st.st_mtime
        elif is_dir:
            yield from expand_pattern(path, rest, skips, stop)


def _excluded(target: dict[str, Any], base: Path, path: Path) -> bool:
    patterns = target.get("exclude", [])
    if not patterns:
        return False
    rel = rel_posix(base, path)
    return any(fnmatch.fnmatchcase(path.name, p) or fnmatch.fnmatchcase(rel, p) for p in patterns)


def list_group_files(folder: Path, regex: re.Pattern, key: str) -> tuple[list[Path], list[Path]]:
    """Files in folder whose first regex group equals key. Returns (files, links)."""
    files: list[Path] = []
    links: list[Path] = []
    try:
        with os.scandir(folder) as iterator:
            entries = sorted(iterator, key=lambda e: e.name)
    except OSError:
        return files, links
    for entry in entries:
        match = regex.match(entry.name)
        if not match or match.group(1) != key:
            continue
        if entry_is_link(entry):
            links.append(Path(entry.path))
            continue
        try:
            if entry.is_dir(follow_symlinks=False):
                continue
        except OSError:
            links.append(Path(entry.path))
            continue
        files.append(Path(entry.path))
    return files, links


def measure_unit(
    unit: Unit,
    target: dict[str, Any],
    regex: re.Pattern | None,
    full_scan: bool,
    stop: Callable[[], bool] | None = None,
) -> bool:
    """(Re)compute mtime, scan and links of a unit. False when the unit no longer exists."""
    unit.links = []
    if unit.kind == "group":
        assert regex is not None and unit.key is not None
        unit.files, unit.links = list_group_files(unit.path, regex, unit.key)
        times = []
        for f in unit.files:
            try:
                times.append(os.lstat(f).st_mtime)
            except OSError:
                continue
        if not times and not unit.links:
            return False
        unit.mtime = max(times) if times else _now()
        return True
    try:
        st = os.lstat(unit.path)
    except FileNotFoundError:
        return False
    except OSError:
        unit.links = [unit.path]
        unit.mtime = _now()
        return True
    if is_link_stat(st):
        unit.links = [unit.path]
        unit.mtime = st.st_mtime
        return True
    unit.mtime = st.st_mtime
    unit.scan = None
    if unit.kind == "dir":
        if target.get("time_basis") != "self":
            unit.scan = scan_tree(unit.path, stop)
            if unit.scan.mtime is not None:
                unit.mtime = unit.scan.mtime
        elif full_scan:
            unit.scan = scan_tree(unit.path, stop)
    return True


def build_units(
    ctx: Context,
    base: Path,
    target: dict[str, Any],
    regex: re.Pattern | None,
    res: TargetResult,
) -> list[Unit] | None:
    """Enumerate units; None when the time budget ran out while listing."""
    skips: list[tuple[Path, str]] = []
    entries = list(expand_pattern(base, target["pattern"].split("/"), skips, ctx.timed_out))
    if ctx.timed_out():
        return None  # the listing may be incomplete
    for path, reason in skips:
        res.skip(rel_posix(ctx.root, path), reason)
    units: list[Unit] = []
    groups: dict[tuple[Path, str], Unit] = {}
    for path, is_dir, _mtime in entries:
        if ctx.timed_out():
            return None
        if _excluded(target, base, path):
            continue
        if regex is not None:
            if is_dir:
                continue
            match = regex.match(path.name)
            if not match:
                continue
            key = match.group(1)
            gkey = (path.parent, key)
            if gkey not in groups:
                unit = Unit("group", path.parent, key, key=key)
                groups[gkey] = unit
                units.append(unit)
            continue
        unit = Unit("dir" if is_dir else "file", path, path.name)
        if measure_unit(unit, target, None, False, ctx.timed_out):
            units.append(unit)
    for unit in list(units):
        if unit.kind == "group":
            if not measure_unit(unit, target, regex, False):
                units.remove(unit)
    if ctx.timed_out():
        return None  # an interrupted scan leaves incomplete times
    return units


# ------------------------------------------------------------------- deletion


def _remove_tree(path: Path, keep: Path | None, failures: list[tuple[Path, str]]) -> None:
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return
    except OSError as error:
        failures.append((path, str(error)))
        return
    if is_link_stat(st):
        failures.append((path, "リンクを検出しました"))
        return
    if not stat.S_ISDIR(st.st_mode):
        if keep is not None and path == keep:
            return
        try:
            remove_file(path)
        except OSError as error:
            failures.append((path, f"{type(error).__name__}: {error}"))
        return
    try:
        with os.scandir(path) as iterator:
            children = [Path(e.path) for e in iterator]
    except OSError as error:
        failures.append((path, str(error)))
        return
    before = len(failures)
    for child in children:
        _remove_tree(child, keep, failures)
    if len(failures) > before or (keep is not None and is_inside(keep, path)):
        return  # something below stays (or the lock is deleted last): the folder cannot be removed yet
    try:
        os.rmdir(path)
    except FileNotFoundError:
        pass
    except OSError as error:
        failures.append((path, f"{type(error).__name__}: {error}"))


def delete_unit(unit: Unit, keep: Path | None) -> list[tuple[Path, str]]:
    """Delete everything of the unit except `keep` (the lock file, removed last). Returns failures."""
    failures: list[tuple[Path, str]] = []
    if unit.kind == "group":
        for f in unit.files:
            if keep is not None and f == keep:
                continue
            try:
                remove_file(f)
            except OSError as error:
                failures.append((f, f"{type(error).__name__}: {error}"))
    elif unit.kind == "file":
        if keep is None or unit.path != keep:
            try:
                remove_file(unit.path)
            except OSError as error:
                failures.append((unit.path, f"{type(error).__name__}: {error}"))
    else:
        _remove_tree(unit.path, keep, failures)
    return failures


def prune_parents(unit: Unit, base: Path, count: int) -> None:
    cur = unit.path if unit.kind == "group" else unit.path.parent
    for _ in range(count):
        if cur == base or not is_inside(cur, base):
            break
        try:
            os.rmdir(cur)
        except OSError:
            break
        cur = cur.parent


def resolve_lock(target: dict[str, Any], base: Path, unit: Unit) -> tuple[Path | None, str | None]:
    """The lock file to coordinate with (K18). (None, None): no coordination. (None, reason): leave the unit."""
    template = target.get("unit_lock")
    if template is None:
        if target.get("orphan_unless_exists") and unit.kind == "file":
            return unit.path, None  # K8: the orphan lock itself must be acquirable
        return None, None
    rel_unit = rel_posix(base, unit.path)
    rel_dir = rel_posix(base, unit.path if unit.kind == "group" else unit.path.parent)
    stem = unit.name[:-5] if unit.name.endswith(".lock") else unit.name
    text = (
        template.replace("{unit}", rel_unit)
        .replace("{name}", unit.name)
        .replace("{key}", unit.key or "")
        .replace("{dir}", "" if rel_dir == "." else rel_dir)
        .replace("{stem}", stem)
    )
    lock = base / text
    if not is_inside(lock.parent.resolve(), base.resolve()):
        return None, "ロックファイルの場所が対象フォルダの外です"
    if not os.path.lexists(lock):
        return None, None
    if path_is_link(lock):
        return None, "ロックファイルがリンクです"
    if not lock.is_file():
        return None, "ロックがファイルではありません"
    return lock, None


def orphan_exists(base: Path, target: dict[str, Any], unit: Unit, stop: Callable[[], bool] | None = None) -> bool:
    """K8: a matching folder (relative to the parent of `path`) still exists. True when `stop()` ends the search."""
    pattern = target["orphan_unless_exists"].replace("{stem}", unit.name[:-5] if unit.name.endswith(".lock") else unit.name)
    parts = pattern.split("/")

    def walk(directory: Path, rest: list[str]) -> bool:
        if stop is not None and stop():
            return True  # cannot tell: keep the lock
        try:
            with os.scandir(directory) as iterator:
                entries = list(iterator)
        except OSError:
            return True  # cannot tell: keep the lock
        for entry in entries:
            if stop is not None and stop():
                return True
            if not fnmatch.fnmatchcase(entry.name, rest[0]):
                continue
            if len(rest) == 1:
                return True
            try:
                if entry.is_dir() and walk(Path(entry.path), rest[1:]):
                    return True
            except OSError:
                return True
        return False

    return walk(base.parent, parts)


# --------------------------------------------------------------- per target


def process_target(ctx: Context, name: str, target: dict[str, Any], default_days: int) -> TargetResult:
    res = TargetResult(name)
    if not target.get("enabled", True):
        res.disabled = True
        return res
    limit = target.get("days", default_days) * 86400
    keep_latest = target.get("keep_latest", 0)
    regex = re.compile(target["group_regex"]) if target.get("group_regex") else None
    base = ctx.root / target["path"]
    rel_base = rel_posix(ctx.root, base)

    link = chain_link(ctx.root, base)
    if link is not None:
        res.skip(rel_posix(ctx.root, link), "基準パスの途中にリンクがあるため対象全体を処理しません")
        return res
    if not base.is_dir():
        return res

    units = build_units(ctx, base, target, regex, res)
    if units is None:
        res.truncated = True
        return res
    res.units = len(units)
    units.sort(key=lambda u: (u.mtime, str(u.path)), reverse=True)
    pending = [u for u in units[keep_latest:] if ctx.now - u.mtime > limit]
    pending.reverse()  # oldest first
    res.expired = len(pending)

    tracked: Tracked | None = None
    for unit in pending:
        if ctx.timed_out():
            res.truncated = True
            return res
        rel = rel_posix(ctx.root, unit.path)

        if target.get("orphan_unless_exists") and orphan_exists(base, target, unit, ctx.timed_out):
            res.expired -= 1
            continue

        reason = _veto(ctx, unit, regex, target)
        if reason is None:
            if tracked is None:
                tracked, message = load_tracked(ctx.root, rel_base, ctx.git_timeout())
                if tracked is None:
                    res.errors.append(f"{name}: {message}（この対象は処理しません）")
                    return res
            if _is_tracked(ctx.root, unit, tracked):
                reason = "Git で追跡されているファイルを含みます"
        if reason is not None:
            res.skip(rel, reason)
            continue

        members = [rel_posix(ctx.root, f) for f in unit.files] if unit.kind == "group" else [rel]
        if ctx.dry_run:
            res.candidate_units += 1
            res.candidates.extend(members)
            continue
        _delete_expired(ctx, res, base, target, regex, limit, unit, rel, members)
    return res


def _veto(ctx: Context, unit: Unit, regex: re.Pattern | None, target: dict[str, Any]) -> str | None:
    """Reasons a unit must not be deleted, other than tracking and locks (K12, K15, K20).

    K15 (b) looks at the unit's own name only; protected names below a unit do not keep it.
    """
    if unit.kind == "dir" and unit.scan is None:
        unit.scan = scan_tree(unit.path, ctx.timed_out)
    if unit.scan is not None and unit.scan.aborted:
        return "時間上限のため走査を中断しました"
    links = list(unit.links) + (unit.scan.links if unit.scan else [])
    if links:
        return f"リンクまたは検査できない枝があります: {rel_posix(ctx.root, links[0])}"
    members = unit.files if unit.kind == "group" else [unit.path]
    if any(fixed_protected(rel_posix(ctx.root, m)) for m in members):
        return "固定の保護対象です"
    if any(protected_name(m.name) for m in members):
        return "保護された名前です"
    return None


def _lock_is_part_of(unit: Unit, lock_path: Path) -> bool:
    """The lock file belongs to the unit, so it is deleted last (after the lock is released)."""
    if unit.kind == "group":
        return lock_path in unit.files
    if unit.kind == "file":
        return lock_path == unit.path
    return is_inside(lock_path, unit.path)


def _is_tracked(root: Path, unit: Unit, tracked: Tracked) -> bool:
    if unit.kind == "group":
        return any(tracked.contains_file(rel_posix(root, f)) for f in unit.files)
    rel = rel_posix(root, unit.path)
    return tracked.contains_any(rel) if unit.kind == "dir" else tracked.contains_file(rel)


def _delete_expired(
    ctx: Context,
    res: TargetResult,
    base: Path,
    target: dict[str, Any],
    regex: re.Pattern | None,
    limit: float,
    unit: Unit,
    rel: str,
    members: list[str],
) -> None:
    base_resolved = base.resolve()
    lock_path, lock_reason = resolve_lock(target, base, unit)
    if lock_reason is not None:
        res.skip(rel, lock_reason)
        return
    stream = None
    if lock_path is not None:
        stream = try_lock_file(lock_path)
        if stream is None:
            res.skip(rel, "ロックされています（使用中）")
            return
    deferred: Path | None = None
    failures: list[tuple[Path, str]] = []
    done = False
    try:
        # Re-evaluate after acquiring the lock: the unit may have been used meanwhile.
        if unit.kind == "dir":
            unit.scan = None
        if not measure_unit(unit, target, regex, True, ctx.timed_out):
            return
        if ctx.now - unit.mtime <= limit:
            res.expired -= 1
            return
        if target.get("orphan_unless_exists") and orphan_exists(base, target, unit, ctx.timed_out):
            res.expired -= 1  # the history folder appeared meanwhile
            return
        reason = _veto(ctx, unit, regex, target)
        if reason is not None:
            res.skip(rel, reason)
            return
        paths = unit.files if unit.kind == "group" else [unit.path]
        if not all(is_inside(p.resolve(), base_resolved) for p in paths):
            res.skip(rel, "解決後のパスが対象フォルダの外です")
            return
        if lock_path is not None and _lock_is_part_of(unit, lock_path):
            deferred = lock_path
        failures = delete_unit(unit, deferred)
        done = True
    finally:
        if stream is not None:
            release_lock(stream)
    if not done:
        return
    if deferred is not None and not failures:
        try:
            remove_file(deferred)
            if unit.kind == "dir":
                cur = deferred.parent
                while is_inside(cur, unit.path):
                    try:
                        os.rmdir(cur)
                    except OSError:
                        break
                    if cur == unit.path:
                        break
                    cur = cur.parent
        except OSError as error:
            if unit.kind != "group":
                failures.append((deferred, f"{type(error).__name__}: {error}"))

    if unit.kind == "group":
        removed = not failures
    else:
        removed = not os.path.lexists(unit.path)
    if removed:
        res.deleted += 1
        res.deleted_paths.extend(members)
        prune = target.get("prune_empty_parents")
        if prune:
            prune_parents(unit, base, prune)
        return
    permission = [f for f in failures if "PermissionError" in f[1] or "FileNotFound" in f[1]]
    other = [f for f in failures if f not in permission]
    res.skip(rel, "一部を削除できませんでした（次回以降に再試行します）")
    for path, message in other:
        res.errors.append(f"{rel_posix(ctx.root, path)}: {message}")


# ------------------------------------------------------------------ whole run


def run_targets(
    ctx: Context,
    cleanup: dict[str, Any],
    names: list[str],
    start: int,
    out: Callable[[str], None] | None = None,
) -> RunSummary:
    """Process `names` (all targets in config order, rotated to start at `start`)."""
    targets = cleanup["targets"]
    default_days = cleanup.get("default_days", DEFAULT_DAYS)
    summary = RunSummary()
    count = len(names)
    order = [(start + i) % count for i in range(count)] if count else []
    for pos, idx in enumerate(order):
        if ctx.timed_out():
            summary.truncated = True
            summary.next_cursor = idx
            return summary
        try:
            res = process_target(ctx, names[idx], targets[names[idx]], default_days)
        except Exception as error:  # one broken target must not stop the others
            res = TargetResult(names[idx])
            res.errors.append(f"{names[idx]}: {type(error).__name__}: {error}")
        summary.results.append(res)
        if out is not None:
            report_target(res, ctx.dry_run, out)
        if res.truncated:
            summary.truncated = True
            summary.next_cursor = (idx + 1) % count
            return summary
    summary.next_cursor = 0
    return summary


def report_target(res: TargetResult, dry_run: bool, out: Callable[[str], None]) -> None:
    if res.disabled:
        out(f"[{res.name}] 無効（enabled = false）")
        return
    if dry_run:
        out(f"[{res.name}] 単位 {res.units} 件、期限切れ {res.expired} 件、候補 {res.candidate_units} 件、スキップ {res.skipped} 件")
        for path in res.candidates:
            out(f"  候補: {path}")
    else:
        out(f"[{res.name}] 単位 {res.units} 件、期限切れ {res.expired} 件、削除 {res.deleted} 件、スキップ {res.skipped} 件")
        for path in res.deleted_paths:
            out(f"  削除: {path}")
    for path, reason in res.skips:
        out(f"  スキップ: {path} ({reason})")
    for message in res.errors:
        out(f"  エラー: {message}")


def execute(
    root: Path,
    cleanup: dict[str, Any],
    *,
    hook: bool = False,
    env: str | None = None,
    dry_run: bool = False,
    force: bool = False,
    selected: list[str] | None = None,
    out: Callable[[str], None] | None = None,
) -> tuple[RunSummary | None, list[str]]:
    """Run cleanup with the marker / lock / throttle rules. Returns (summary or None when nothing ran, messages)."""
    messages: list[str] = []
    all_names = list(cleanup["targets"])
    if selected:
        unknown = [n for n in selected if n not in cleanup["targets"]]
        if unknown:
            raise ValueError(f"未知の対象です: {', '.join(unknown)}")
        names = [n for n in all_names if n in selected]
    else:
        names = all_names

    results_dir = root / RESULTS_DIR
    marker_path = results_dir / MARKER_NAME
    lock_stream = None
    if not dry_run:
        try:
            results_dir.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise RuntimeError(f"{RESULTS_DIR} を作成できません: {error}") from error
        lock_stream = try_lock_file(results_dir / LOCK_NAME)
        if lock_stream is None:
            messages.append("別の掃除が実行中のため何もしません")
            return None, messages
    try:
        marker = read_marker(marker_path)
        now = _now()
        env_name = env or "manual"
        if not (force or dry_run):
            interval = cleanup.get("interval_hours", DEFAULT_INTERVAL_HOURS) * 3600
            last_run = _parse_iso(marker.get("last_run"))
            last_attempt = _parse_iso(marker.get("last_attempt"))
            if last_run is not None and last_run <= now < last_run + interval:
                messages.append(f"前回実行（{marker['last_run']}）から {cleanup.get('interval_hours', DEFAULT_INTERVAL_HOURS)} 時間未満のため何もしません（--force で無視）")
                return None, messages
            if last_attempt is not None and last_attempt <= now < last_attempt + ATTEMPT_INTERVAL_SECONDS:
                messages.append(f"前回の試行（{marker['last_attempt']}）から1時間未満のため何もしません（--force で無視）")
                return None, messages
        if hook and not cleanup.get("enabled", True) and not dry_run:
            marker.update(last_attempt=_iso(now), last_env=env_name)
            write_marker(marker_path, marker)
            messages.append("cleanup.enabled = false のため削除しません")
            return None, messages

        budget = cleanup.get("time_budget_seconds", DEFAULT_TIME_BUDGET)
        ctx = Context(root=root, now=now, deadline=_monotonic() + budget, dry_run=dry_run)
        start = 0
        if not selected:
            cursor = marker.get("cursor")
            if isinstance(cursor, int) and not isinstance(cursor, bool) and 0 <= cursor < len(names):
                start = cursor
        summary = run_targets(ctx, cleanup, names, start, out)

        if not dry_run and not selected:
            stamp = _iso(now)
            marker["last_attempt"] = stamp
            marker["last_env"] = env_name
            marker["cursor"] = summary.next_cursor
            if not summary.truncated:
                marker["last_run"] = stamp
            write_marker(marker_path, marker)
        return summary, messages
    finally:
        if lock_stream is not None:
            release_lock(lock_stream)


# ------------------------------------------------------------------------ CLI


def load_harness():
    spec = importlib.util.spec_from_file_location("harness_cleanup", HARNESS)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look the defining module up here
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(spec.name, None)
        raise
    return module


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Delete expired logs and runtime state under .harness.")
    parser.add_argument("--hook", action="store_true", help="SessionStart mode: no stdout, always exit 0")
    parser.add_argument("--env", choices=ENVIRONMENTS, help="environment name recorded as last_env")
    parser.add_argument("--dry-run", action="store_true", help="list candidates; delete nothing; keep the marker")
    parser.add_argument("--force", action="store_true", help="ignore the run interval")
    parser.add_argument("--root", help="base path (default: the repository of this script)")
    parser.add_argument("--target", action="append", default=[], help="only this target (repeatable; the marker is not updated)")
    return parser


def _is_hook_argv(argv: list[str]) -> bool:
    """`--hook` or an argparse abbreviation of it (`--ho`...)."""
    return any(len(a) >= 4 and "--hook".startswith(a) for a in argv)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(Exception):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    if not _is_hook_argv(argv):
        return _run(argv)
    # Hook mode must never fail the session start: exit 0 whatever happens (SystemExit and Ctrl-C included),
    # and never write to stdout (argparse --help would).
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            return _run(argv)
    except BaseException as error:  # noqa: BLE001
        with contextlib.suppress(BaseException):
            print(f"cleanup: {type(error).__name__}: {error}", file=sys.stderr)
        return 0


def _run(argv: list[str]) -> int:
    hook = _is_hook_argv(argv)
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exit_:
        if hook:
            raise
        return int(exit_.code or 0)
    hook = args.hook
    root = Path(args.root).resolve() if args.root else SCRIPT_ROOT

    def fail(message: str) -> int:
        print(f"cleanup: {message}", file=sys.stderr)
        return 0 if hook else 1

    out: Callable[[str], None] | None = None if hook else print

    try:
        harness = load_harness()
        cleanup = harness.load_cleanup_config(root)
        summary, messages = execute(
            root,
            cleanup,
            hook=hook,
            env=args.env,
            dry_run=args.dry_run,
            force=args.force,
            selected=args.target or None,
            out=out,
        )
    except Exception as error:
        return fail(f"{type(error).__name__}: {error}")

    if not hook:
        for message in messages:
            print(message)
        if summary is not None and summary.truncated:
            print("時間上限で打ち切りました（残りは次回以降に処理します）")
        if summary is not None:
            for message in summary.errors:
                print(f"cleanup: {message}", file=sys.stderr)
        return 0

    if summary is not None and (summary.deleted or summary.errors):
        line = f"cleanup: deleted {summary.deleted}, skipped {summary.skipped}"
        if summary.errors:
            line += f", errors {len(summary.errors)}: {'; '.join(summary.errors)[:300]}"
        print(" ".join(line.split()), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
