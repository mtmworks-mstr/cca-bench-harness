"""cleanup_logs.py（ログ・実行状態の保持期間つき削除）の単体テスト。

実リポジトリには触れず、Path(tempfile.mkdtemp()).resolve() に `git init` した fixture を作り、
`--root` で実行する。K15（追跡済みファイルの保護）により git が使えないと削除が全面停止するため、
削除を確かめるテストは実 git 前提とし、git が無い環境では skipUnless でスキップする。
リンクのテストは Windows では junction、POSIX では symlink を使い、作成できない環境ではスキップする。
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from collections import namedtuple
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / ".harness/scripts/cleanup_logs.py"
REAL_CONFIG = ROOT / ".harness/config/harness.toml"
REAL_CLEANUP_CONFIG = ROOT / ".harness/config/cleanup.toml"

_spec = importlib.util.spec_from_file_location("cleanup_logs_under_test", SCRIPT)
cl = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = cl
_spec.loader.exec_module(cl)

HAS_GIT = shutil.which("git") is not None
DAY = 86400
NOW = 1_800_000_000.0
Result = namedtuple("Result", "code out err")

REQUESTS = ".harness/state/skills/agent-dispatch/requests"
HISTORY = ".harness/state/skills/agent-dispatch"
LOCKS = ".harness/state/skills/agent-dispatch/.locks"
COMPACT = ".harness/state/compact-plus"
SUBAGENT = ".harness/state/subagent-history"
CONTEXT = ".harness/state/memory/context"
RESULTS = ".harness/.harness-results"
BACKUPS = ".harness/.harness-results/deploy-backup"
MARKER = ".harness/.harness-results/.cleanup-last-run.json"
LOCAL = ".harness/config/cleanup.local.toml"
KEY_A, KEY_B, KEY_C = "a" * 64, "b" * 64, "c" * 64


def make_link(link: Path, target: Path) -> None:
    """Windows: junction, POSIX: symlink. Skip when the link cannot be created."""
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(target), str(link))
        else:
            os.symlink(target, link, target_is_directory=True)
    except (OSError, ImportError, AttributeError, NotImplementedError) as error:
        raise unittest.SkipTest(f"リンクを作成できないためスキップ: {error}")


def _rmtree_onerror(func, path, _info):
    with contextlib.suppress(OSError):
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        func(path)


@unittest.skipUnless(HAS_GIT, "git が無い環境では K15（追跡の確認）により削除できないためスキップ")
class CleanupBase(unittest.TestCase):
    init_git = True

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.links: list[Path] = []
        self.extra_dirs: list[Path] = []
        self.addCleanup(self._cleanup_dirs)
        (self.root / ".harness/config").mkdir(parents=True)
        shutil.copy(REAL_CONFIG, self.root / ".harness/config/harness.toml")
        shutil.copy(REAL_CLEANUP_CONFIG, self.root / ".harness/config/cleanup.toml")
        if self.init_git:
            self.git("init", "-q")

    def _cleanup_dirs(self) -> None:
        for link in self.links:
            with contextlib.suppress(OSError):
                os.rmdir(link)
            with contextlib.suppress(OSError):
                os.unlink(link)
        for path in [self.root, *self.extra_dirs]:
            shutil.rmtree(path, onerror=_rmtree_onerror)

    # ------------------------------------------------------------- helpers
    def git(self, *args: str) -> None:
        subprocess.run(["git", "-C", str(self.root), *args], check=True, stdin=subprocess.DEVNULL, capture_output=True)

    def put(self, rel: str, age: float = 0.0, text: str = "x", track: bool = False) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        os.utime(path, (NOW - age, NOW - age))
        if track:
            self.git("add", "-f", "--", rel)
        return path

    def set_dir_age(self, rel: str, age: float) -> None:
        os.utime(self.root / rel, (NOW - age, NOW - age))

    def outside(self) -> Path:
        path = Path(tempfile.mkdtemp()).resolve()
        self.extra_dirs.append(path)
        return path

    def link(self, rel: str, target: Path) -> None:
        link = self.root / rel
        make_link(link, target)
        self.links.append(link)

    def exists(self, rel: str) -> bool:
        return os.path.lexists(self.root / rel)

    def write_local(self, text: str) -> None:
        (self.root / LOCAL).write_text(text, encoding="utf-8")

    def enable(self, value: bool = True) -> None:
        self.write_local(f"[cleanup]\nenabled = {'true' if value else 'false'}\n")

    def add_target(self, name: str, path: str, pattern: str, days: int = 1) -> None:
        config = self.root / ".harness/config/cleanup.toml"
        text = config.read_text(encoding="utf-8")
        text += f'\n[cleanup.targets.{name}]\npath = "{path}"\npattern = "{pattern}"\ndays = {days}\n'
        config.write_text(text, encoding="utf-8")

    def marker(self) -> dict:
        return json.loads((self.root / MARKER).read_text(encoding="utf-8"))

    def run_cleanup(self, *argv: str, now: float = NOW) -> Result:
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cl, "_now", lambda: now), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cl.main(["--root", str(self.root), *argv])
        return Result(code, out.getvalue(), err.getvalue())

    def run_targets(self, *names: str, extra: tuple[str, ...] = ("--force",), now: float = NOW) -> Result:
        argv = list(extra)
        for name in names:
            argv += ["--target", name]
        return self.run_cleanup(*argv, now=now)

    def target_names(self) -> list[str]:
        return list(cl.load_harness().load_cleanup_config(self.root)["targets"])


# ------------------------------------------------------------ 期限と対象ごとの境界
class RetentionTests(CleanupBase):
    def test_requests_one_day_boundary(self) -> None:
        self.put(f"{REQUESTS}/exact.txt", DAY)
        self.put(f"{REQUESTS}/over.txt", DAY + 1)
        self.put(f"{REQUESTS}/fresh.txt", DAY - 60)
        self.put(f"{REQUESTS}/old.txt", 5 * DAY)
        result = self.run_targets("agent-dispatch-requests")
        self.assertEqual(result.code, 0, result.err)
        self.assertTrue(self.exists(f"{REQUESTS}/exact.txt"), "ちょうど days は期限内（> 判定）")
        self.assertTrue(self.exists(f"{REQUESTS}/fresh.txt"))
        self.assertFalse(self.exists(f"{REQUESTS}/over.txt"))
        self.assertFalse(self.exists(f"{REQUESTS}/old.txt"))
        self.assertIn(f"削除: {REQUESTS}/over.txt", result.out)

    def test_default_days_applies_and_pattern_limits_units(self) -> None:
        self.put(f"{SUBAGENT}/claude/records/over.json", 30 * DAY + 1)
        self.put(f"{SUBAGENT}/claude/records/exact.json", 30 * DAY)
        self.put(f"{SUBAGENT}/codex/records/old.json", 90 * DAY)
        self.put(f"{SUBAGENT}/claude/records/old.txt", 90 * DAY)  # パターン外
        self.put(f"{SUBAGENT}/claude/other.json", 90 * DAY)  # パターン外
        self.run_targets("subagent-history")
        self.assertFalse(self.exists(f"{SUBAGENT}/claude/records/over.json"))
        self.assertFalse(self.exists(f"{SUBAGENT}/codex/records/old.json"))
        self.assertTrue(self.exists(f"{SUBAGENT}/claude/records/exact.json"))
        self.assertTrue(self.exists(f"{SUBAGENT}/claude/records/old.txt"))
        self.assertTrue(self.exists(f"{SUBAGENT}/claude/other.json"))

    def test_harness_results_keep_latest_exclude_and_marker(self) -> None:
        for i in range(8):
            self.put(f"{RESULTS}/run-{i}/log.txt", (40 + i) * DAY)
        self.put(f"{RESULTS}/.cleanup-old.json", 100 * DAY)
        self.put(f"{BACKUPS}/b1/a.txt", 100 * DAY)
        self.run_targets("harness-results")
        for i in range(5):
            self.assertTrue(self.exists(f"{RESULTS}/run-{i}"), f"新しい5件は期限切れでも残る: run-{i}")
        for i in range(5, 8):
            self.assertFalse(self.exists(f"{RESULTS}/run-{i}"))
        self.assertTrue(self.exists(f"{RESULTS}/.cleanup-old.json"), ".cleanup-* は対象外")
        self.assertTrue(self.exists(f"{BACKUPS}/b1/a.txt"), "deploy-backup は harness-results の対象外")

    def test_future_mtime_is_treated_as_new(self) -> None:
        self.put(f"{REQUESTS}/future.txt", -10 * DAY)
        self.put(f"{COMPACT}/claude/threads/t1/state.md", -10 * DAY)
        self.run_targets("agent-dispatch-requests", "compact-plus")
        self.assertTrue(self.exists(f"{REQUESTS}/future.txt"))
        self.assertTrue(self.exists(f"{COMPACT}/claude/threads/t1/state.md"))

    def test_read_only_file_is_deleted(self) -> None:
        path = self.put(f"{REQUESTS}/ro.txt", 5 * DAY)
        os.chmod(path, stat.S_IREAD)
        result = self.run_targets("agent-dispatch-requests")
        self.assertEqual(result.code, 0, result.err)
        self.assertFalse(self.exists(f"{REQUESTS}/ro.txt"))

    def test_local_days_override_is_applied(self) -> None:
        self.write_local("[cleanup.targets.agent-dispatch-requests]\ndays = 5\n")
        self.put(f"{REQUESTS}/three.txt", 3 * DAY)
        self.put(f"{REQUESTS}/six.txt", 6 * DAY)
        self.run_targets("agent-dispatch-requests")
        self.assertTrue(self.exists(f"{REQUESTS}/three.txt"))
        self.assertFalse(self.exists(f"{REQUESTS}/six.txt"))


# ------------------------------------------------------------ 単位・グループ
class UnitTests(CleanupBase):
    def test_compact_plus_thread_is_deleted_as_a_whole(self) -> None:
        for name in (".lock", "checkpoint.json", "recovery.json", "state.md", "backups/1.jsonl"):
            self.put(f"{COMPACT}/claude/threads/old/{name}", 40 * DAY)
            self.put(f"{COMPACT}/codex/threads/old2/{name}", 40 * DAY)
        for name in ("state.md", "backups/1.jsonl", "backups/2.jsonl"):
            self.put(f"{COMPACT}/claude/threads/mixed/{name}", 40 * DAY)
        self.put(f"{COMPACT}/claude/threads/mixed/backups/new.jsonl", 1 * DAY)
        self.put(f"{COMPACT}/claude/other.txt", 90 * DAY)
        result = self.run_targets("compact-plus")
        self.assertEqual(result.code, 0, result.err)
        self.assertFalse(self.exists(f"{COMPACT}/claude/threads/old"))
        self.assertFalse(self.exists(f"{COMPACT}/codex/threads/old2"))
        for name in ("state.md", "backups/1.jsonl", "backups/2.jsonl", "backups/new.jsonl"):
            self.assertTrue(self.exists(f"{COMPACT}/claude/threads/mixed/{name}"), "配下に新しいファイルがあれば全体が残る")
        self.assertTrue(self.exists(f"{COMPACT}/claude/other.txt"))
        self.assertTrue(self.exists(f"{COMPACT}/claude/threads"))

    def test_history_uses_newest_mtime_not_path_dates_and_prunes_empty_parents(self) -> None:
        self.put(f"{HISTORY}/2025/01/parentOld/claude/topic.md", 40 * DAY)
        self.put(f"{HISTORY}/2025/01/parentOld/backups/x.md", 41 * DAY)
        self.put(f"{HISTORY}/2025/01/parentLong/codex/t.md", 400 * DAY)
        self.put(f"{HISTORY}/2025/01/parentLong/codex/backups/new.md", 1 * DAY)  # 月は古いが使用中
        self.put(f"{HISTORY}/2025/02/parentGone/x.md", 40 * DAY)
        self.put(f"{HISTORY}/2024/12/parentGone2/x.md", 400 * DAY)
        self.put(f"{HISTORY}/agents.json", 400 * DAY)
        result = self.run_targets("agent-dispatch-history")
        self.assertEqual(result.code, 0, result.err)
        self.assertFalse(self.exists(f"{HISTORY}/2025/01/parentOld"))
        self.assertTrue(self.exists(f"{HISTORY}/2025/01/parentLong/codex/t.md"), "最新 mtime で判定し、年月の名前は使わない")
        self.assertFalse(self.exists(f"{HISTORY}/2025/02"), "空になった月フォルダは削除する")
        self.assertFalse(self.exists(f"{HISTORY}/2024"), "空になった年フォルダも削除する（prune_empty_parents = 2）")
        self.assertTrue(self.exists(f"{HISTORY}/2025/01"))
        self.assertTrue(self.exists(HISTORY))
        self.assertTrue(self.exists(f"{HISTORY}/agents.json"))

    def test_orphan_locks_only(self) -> None:
        self.put(f"{LOCKS}/orphan.lock", 40 * DAY)
        self.put(f"{LOCKS}/live.lock", 40 * DAY)
        self.put(f"{HISTORY}/2025/01/live/a.md", 1 * DAY)  # 対応する履歴フォルダがある
        self.put(f"{LOCKS}/young.lock", 1 * DAY)
        self.put(f"{LOCKS}/note.txt", 40 * DAY)  # パターン外
        self.run_targets("agent-dispatch-locks")
        self.assertFalse(self.exists(f"{LOCKS}/orphan.lock"))
        self.assertTrue(self.exists(f"{LOCKS}/live.lock"), "対応フォルダがあれば残す")
        self.assertTrue(self.exists(f"{LOCKS}/young.lock"))
        self.assertTrue(self.exists(f"{LOCKS}/note.txt"))

    def test_memory_context_group_is_judged_by_newest_member(self) -> None:
        env = f"{CONTEXT}/claude"
        self.put(f"{env}/{KEY_A}.json", 40 * DAY)
        self.put(f"{env}/{KEY_A}-stop.json", 1 * DAY)  # 新しい -stop.json がグループを守る
        self.put(f"{env}/{KEY_A}.lock", 40 * DAY)
        for name in (f"{KEY_B}.json", f"{KEY_B}-stop.json", f"{KEY_B}.lock"):
            self.put(f"{env}/{name}", 40 * DAY)
        self.put(f"{env}/notes.txt", 90 * DAY)
        self.put(f"{env}/{KEY_B}.json.bak", 90 * DAY)
        self.put(f"{env}/bad.json", 90 * DAY)
        result = self.run_targets("memory-context")
        self.assertEqual(result.code, 0, result.err)
        for name in (f"{KEY_A}.json", f"{KEY_A}-stop.json", f"{KEY_A}.lock"):
            self.assertTrue(self.exists(f"{env}/{name}"), name)
        for name in (f"{KEY_B}.json", f"{KEY_B}-stop.json", f"{KEY_B}.lock"):
            self.assertFalse(self.exists(f"{env}/{name}"), name)
        for name in ("notes.txt", f"{KEY_B}.json.bak", "bad.json"):
            self.assertTrue(self.exists(f"{env}/{name}"), "パターン外のファイルは削除しない")

    def test_deploy_backup_keeps_latest_three_even_when_expired(self) -> None:
        for i in range(5):
            self.put(f"{BACKUPS}/run-{i}/a.txt", (40 + i) * DAY)
            self.set_dir_age(f"{BACKUPS}/run-{i}", (40 + i) * DAY)
        self.run_targets("deploy-backup")
        for i in range(3):
            self.assertTrue(self.exists(f"{BACKUPS}/run-{i}"), f"直近3件は期限切れでも残る: run-{i}")
        for i in (3, 4):
            self.assertFalse(self.exists(f"{BACKUPS}/run-{i}"))

    def test_deploy_backup_time_basis_self_ignores_old_files_inside(self) -> None:
        # 配備は copy2 で古い mtime を引き継ぐ。フォルダ自身の mtime で判定しないと新しい退避が消える（K17）。
        # keep_latest は正の整数（0 は不正）なので 1 にし、守られるのが new の1件だけであることを使う。
        self.write_local("[cleanup.targets.deploy-backup]\nkeep_latest = 1\n")
        for name, age in (("new", 1), ("recent", 2)):
            self.put(f"{BACKUPS}/{name}/a.txt", 100 * DAY)
            self.set_dir_age(f"{BACKUPS}/{name}", age * DAY)
        for i in range(3):
            self.put(f"{BACKUPS}/old-{i}/a.txt", 100 * DAY)
            self.set_dir_age(f"{BACKUPS}/old-{i}", (50 + i) * DAY)
        self.run_targets("deploy-backup")
        self.assertTrue(self.exists(f"{BACKUPS}/new/a.txt"))
        self.assertTrue(self.exists(f"{BACKUPS}/recent/a.txt"), "keep_latest の外でも、フォルダ自身が期限内なら残る")
        for i in range(3):
            self.assertFalse(self.exists(f"{BACKUPS}/old-{i}"))


# ------------------------------------------------------------ 保護（K15）
class ProtectionTests(CleanupBase):
    def test_fixed_protected_paths_survive_any_config(self) -> None:
        protected = [
            ".harness/state/memory/long-term/2026/12/m-1.md",
            ".harness/state/memory/sessions/2026/12/s-1/summary.md",
            ".harness/state/skills/repository-memory/improvement-plans/p.md",
        ]
        for rel in protected:
            self.put(rel, 400 * DAY)
        self.add_target("p-long", ".harness/state/memory/long-term", "*/*/*")
        self.add_target("p-sessions", ".harness/state/memory/sessions", "*/*/*")
        self.add_target("p-skills", ".harness/state/skills/repository-memory", "*/*")
        self.add_target("p-parent", ".harness/state/memory", "*")
        result = self.run_targets("p-long", "p-sessions", "p-skills", "p-parent")
        self.assertEqual(result.code, 0, result.err)
        for rel in protected:
            self.assertTrue(self.exists(rel), rel)
        self.assertIn("固定の保護対象です", result.out)

    def test_protected_names_survive_and_plain_files_are_deleted(self) -> None:
        base = ".harness/state/custom"
        for name in ("agents.json", ".gitignore", "README.md", ".cleanup-x"):
            self.put(f"{base}/{name}", 400 * DAY)
        self.put(f"{base}/plain.txt", 400 * DAY)
        self.put(f"{base}/dir-readme/sub/deeper/README.md", 400 * DAY)  # 配下の保護名は単位を残さない
        self.put(f"{base}/dir-readme/old.txt", 400 * DAY)
        self.put(f"{base}/dir-agents/agents.json", 400 * DAY)
        self.add_target("custom", base, "*")
        self.run_targets("custom")
        self.assertFalse(self.exists(f"{base}/plain.txt"))
        for name in ("agents.json", ".gitignore", "README.md", ".cleanup-x"):
            self.assertTrue(self.exists(f"{base}/{name}"), name)
        for name in ("dir-readme", "dir-agents"):
            self.assertFalse(self.exists(f"{base}/{name}"), f"配下の保護名だけでは単位を残さない: {name}")

    def test_unit_folder_named_as_protected_name_is_kept(self) -> None:
        base = ".harness/state/custom-dir"
        self.put(f"{base}/README.md/inner.txt", 400 * DAY)
        self.put(f"{base}/.cleanup-keep/inner.txt", 400 * DAY)
        self.put(f"{base}/plain/inner.txt", 400 * DAY)
        self.add_target("custom-dir", base, "*")
        self.run_targets("custom-dir")
        self.assertTrue(self.exists(f"{base}/README.md/inner.txt"), "単位自身が保護名なら配下ごと残す")
        self.assertTrue(self.exists(f"{base}/.cleanup-keep/inner.txt"))
        self.assertFalse(self.exists(f"{base}/plain"))

    def test_deploy_backup_with_readme_and_gitignore_inside_is_deleted(self) -> None:
        for i in range(5):
            self.put(f"{BACKUPS}/run-{i}/README.md", (40 + i) * DAY)
            self.put(f"{BACKUPS}/run-{i}/.gitignore", (40 + i) * DAY)
            self.set_dir_age(f"{BACKUPS}/run-{i}", (40 + i) * DAY)
        self.run_targets("deploy-backup")
        for i in (3, 4):
            self.assertFalse(self.exists(f"{BACKUPS}/run-{i}"), "退避に README.md・.gitignore があっても削除される")
        self.assertTrue(self.exists(f"{BACKUPS}/run-0/README.md"))

    def test_protected_name_case_follows_the_platform(self) -> None:
        names = ("README.MD", "AGENTS.JSON", ".CLEANUP-x", ".GitIgnore")
        if os.name == "nt":
            for name in names:
                self.assertTrue(cl.protected_name(name), name)
        else:
            for name in names:
                self.assertFalse(cl.protected_name(name), name)
        base = ".harness/state/custom-case"
        for name in names:
            self.put(f"{base}/{name}", 400 * DAY)
        self.add_target("custom-case", base, "*")
        self.run_targets("custom-case")
        for name in names:
            self.assertEqual(self.exists(f"{base}/{name}"), os.name == "nt", name)

    @unittest.skipIf(os.name == "nt", "POSIX のみ: git が非 UTF-8 のファイル名をそのまま出力する")
    def test_tracked_non_utf8_file_name_is_kept(self) -> None:
        base = ".harness/state/custom-bytes"
        name = os.fsdecode(b"bad-\xff.txt")
        try:
            self.put(f"{base}/{name}", 400 * DAY, track=True)
        except (OSError, UnicodeError, subprocess.CalledProcessError) as error:
            self.skipTest(f"非 UTF-8 のファイル名を作成・追跡できないためスキップ: {error}")
        self.put(f"{base}/loose.txt", 400 * DAY)
        self.add_target("custom-bytes", base, "*")
        result = self.run_targets("custom-bytes")
        self.assertEqual(result.code, 0, result.err)
        self.assertTrue(self.exists(f"{base}/{name}"), "追跡済みの非 UTF-8 名のファイルを削除しない")
        self.assertFalse(self.exists(f"{base}/loose.txt"))

    def test_git_timeout_fails_closed(self) -> None:
        self.put(f"{REQUESTS}/old.txt", 5 * DAY)
        seen = {}

        def timeout(*args, **kwargs):
            seen.update(kwargs)
            raise subprocess.TimeoutExpired("git", kwargs.get("timeout"))

        with mock.patch.object(cl.subprocess, "run", side_effect=timeout):
            result = self.run_targets("agent-dispatch-requests")
        self.assertEqual(result.code, 0)
        self.assertLessEqual(seen.get("timeout"), cl.GIT_TIMEOUT_SECONDS)
        self.assertLess(cl.GIT_TIMEOUT_SECONDS, 10)
        self.assertIn("タイムアウト", result.err)
        self.assertTrue(self.exists(f"{REQUESTS}/old.txt"), "git が応答しない対象は削除しない")

    def test_git_timeout_never_outlives_the_remaining_budget(self) -> None:
        now = [100.0]
        with mock.patch.object(cl, "_monotonic", side_effect=lambda: now[0]):
            ctx = cl.Context(root=self.root, now=0.0, deadline=105.0, dry_run=True)
            self.assertEqual(ctx.git_timeout(), cl.GIT_TIMEOUT_SECONDS)  # 5 s left: capped by the fixed limit
            now[0] = 103.0
            self.assertEqual(ctx.git_timeout(), 2.0)  # 2 s left: bounded by the budget
            now[0] = 104.9
            self.assertEqual(ctx.git_timeout(), 0.5)  # nearly spent: at least 0.5 s
            self.assertEqual(cl.Context(self.root, 0.0, None, True).git_timeout(), cl.GIT_TIMEOUT_SECONDS)

    def test_units_containing_tracked_files_are_kept(self) -> None:
        base = ".harness/state/custom2"
        self.put(f"{base}/tracked_dir/a.txt", 400 * DAY, track=True)
        self.put(f"{base}/tracked_dir/b.txt", 400 * DAY)
        self.put(f"{base}/tracked_file.txt", 400 * DAY, track=True)
        self.put(f"{base}/loose.txt", 400 * DAY)
        self.put(f"{base}/loose_dir/c.txt", 400 * DAY)
        self.add_target("custom2", base, "*")
        result = self.run_targets("custom2")
        self.assertEqual(result.code, 0, result.err)
        self.assertTrue(self.exists(f"{base}/tracked_dir/a.txt"))
        self.assertTrue(self.exists(f"{base}/tracked_dir/b.txt"), "追跡ファイルを含む単位は全体を残す")
        self.assertTrue(self.exists(f"{base}/tracked_file.txt"))
        self.assertFalse(self.exists(f"{base}/loose.txt"))
        self.assertFalse(self.exists(f"{base}/loose_dir"))
        self.assertIn("Git で追跡されているファイルを含みます", result.out)

    def test_local_config_cannot_point_at_other_places(self) -> None:
        keep = self.put(".harness/state/memory/long-term/2026/12/m-1.md", 400 * DAY)
        for text in (
            '[cleanup.targets.agent-dispatch-requests]\npath = ".harness/state/memory/long-term"\n',
            '[cleanup.targets.extra]\npath = ".harness/state/memory"\npattern = "*"\n',
            '[cleanup.targets.agent-dispatch-requests]\nunit_lock = "{unit}/x"\n',
        ):
            self.write_local(text)
            result = self.run_cleanup("--force")
            self.assertEqual(result.code, 1, text)
            self.assertTrue(keep.exists())

    def test_git_missing_fails_closed(self) -> None:
        self.put(f"{REQUESTS}/old.txt", 5 * DAY)
        with mock.patch.object(cl.subprocess, "run", side_effect=FileNotFoundError("git")):
            manual = self.run_targets("agent-dispatch-requests")
        self.assertEqual(manual.code, 0)
        self.assertIn("git", manual.err)
        self.assertTrue(self.exists(f"{REQUESTS}/old.txt"), "追跡を確認できない対象は削除しない")
        self.enable()
        with mock.patch.object(cl.subprocess, "run", side_effect=FileNotFoundError("git")):
            hook = self.run_cleanup("--hook", "--env", "claude", "--force")
        self.assertEqual((hook.code, hook.out), (0, ""))
        self.assertIn("errors 1", hook.err)
        self.assertTrue(self.exists(f"{REQUESTS}/old.txt"))


class NotAGitRepositoryTests(CleanupBase):
    init_git = False

    def test_git_failure_keeps_files_and_exits_zero(self) -> None:
        self.put(f"{REQUESTS}/old.txt", 5 * DAY)
        with mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": str(self.root.parent)}):
            result = self.run_targets("agent-dispatch-requests")
        self.assertEqual(result.code, 0)
        self.assertIn("git ls-files", result.err)
        self.assertTrue(self.exists(f"{REQUESTS}/old.txt"))


# ------------------------------------------------------------ リンク（K12・K20）
class LinkTests(CleanupBase):
    def make_outside_file(self, sub: str = "old.txt") -> tuple[Path, Path]:
        outside = self.outside()
        target = outside / sub
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("x", encoding="utf-8")
        os.utime(target, (NOW - 100 * DAY, NOW - 100 * DAY))
        return outside, target

    def test_base_path_is_a_link(self) -> None:
        outside, target = self.make_outside_file()
        self.link(REQUESTS, outside)
        result = self.run_targets("agent-dispatch-requests")
        self.assertEqual(result.code, 0, result.err)
        self.assertTrue(target.exists())
        self.assertIn("リンク", result.out)

    def test_environment_folder_in_pattern_is_a_link(self) -> None:
        outside, target = self.make_outside_file("threads/t1/f.txt")
        self.link(f"{COMPACT}/claude", outside)
        result = self.run_targets("compact-plus")
        self.assertTrue(target.exists())
        self.assertIn("リンク", result.out)

    def test_threads_folder_in_pattern_is_a_link(self) -> None:
        outside, target = self.make_outside_file("t1/f.txt")
        self.link(f"{COMPACT}/claude/threads", outside)
        result = self.run_targets("compact-plus")
        self.assertTrue(target.exists())
        self.assertIn("リンク", result.out)

    def test_unit_is_a_link_and_other_units_continue(self) -> None:
        outside, target = self.make_outside_file()
        self.link(f"{COMPACT}/claude/threads/t1", outside)
        self.put(f"{COMPACT}/claude/threads/t2/state.md", 40 * DAY)
        result = self.run_targets("compact-plus")
        self.assertTrue(target.exists())
        self.assertFalse(self.exists(f"{COMPACT}/claude/threads/t2"))
        self.assertIn("リンク", result.out)

    def test_link_inside_unit_keeps_the_whole_unit(self) -> None:
        outside, target = self.make_outside_file()
        self.put(f"{COMPACT}/claude/threads/t1/a.txt", 40 * DAY)
        self.link(f"{COMPACT}/claude/threads/t1/backups/linked", outside)
        result = self.run_targets("compact-plus")
        self.assertTrue(target.exists())
        self.assertTrue(self.exists(f"{COMPACT}/claude/threads/t1/a.txt"), "リンクを含む単位は全体を残す")
        self.assertIn("リンク", result.out)

    def test_file_symlink_unit_is_not_followed(self) -> None:
        outside, target = self.make_outside_file()
        link = self.root / REQUESTS / "link.txt"
        link.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.symlink(target, link)
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"ファイルの symlink を作成できないためスキップ: {error}")
        self.links.append(link)
        self.run_targets("agent-dispatch-requests")
        self.assertTrue(target.exists())
        self.assertTrue(os.path.lexists(link))


# ------------------------------------------------------------ ロックとの協調（K18）
class LockTests(CleanupBase):
    def test_locked_compact_plus_thread_stays_whole_and_others_are_deleted(self) -> None:
        for name in (".lock", "state.md", "backups/1.jsonl"):
            self.put(f"{COMPACT}/claude/threads/busy/{name}", 40 * DAY)
            self.put(f"{COMPACT}/claude/threads/idle/{name}", 40 * DAY)
        held = cl.try_lock_file(self.root / COMPACT / "claude/threads/busy/.lock")
        self.assertIsNotNone(held, "テストがロックを取得できる")
        try:
            result = self.run_targets("compact-plus")
        finally:
            cl.release_lock(held)
        self.assertEqual(result.code, 0, result.err)
        for name in (".lock", "state.md", "backups/1.jsonl"):
            self.assertTrue(self.exists(f"{COMPACT}/claude/threads/busy/{name}"), "ロック中の単位は全体が残る")
        self.assertFalse(self.exists(f"{COMPACT}/claude/threads/idle"))
        self.assertIn("ロックされています", result.out)
        again = self.run_targets("compact-plus")
        self.assertEqual(again.code, 0, again.err)
        self.assertFalse(self.exists(f"{COMPACT}/claude/threads/busy"), "ロックを手放せば次回削除される")

    def test_locked_history_parent_stays_and_lock_file_is_kept(self) -> None:
        self.put(f"{HISTORY}/2025/01/p1/claude/t.md", 40 * DAY)
        self.put(f"{LOCKS}/p1.lock", 40 * DAY)
        held = cl.try_lock_file(self.root / LOCKS / "p1.lock")
        self.assertIsNotNone(held)
        try:
            result = self.run_targets("agent-dispatch-history")
        finally:
            cl.release_lock(held)
        self.assertEqual(result.code, 0, result.err)
        self.assertTrue(self.exists(f"{HISTORY}/2025/01/p1/claude/t.md"))
        again = self.run_targets("agent-dispatch-history")
        self.assertFalse(self.exists(f"{HISTORY}/2025/01/p1"))
        self.assertTrue(self.exists(f"{LOCKS}/p1.lock"), "履歴側の掃除は .locks のファイルを消さない")
        self.assertEqual(again.code, 0)

    def test_locked_orphan_lock_is_kept(self) -> None:
        self.put(f"{LOCKS}/held.lock", 40 * DAY)
        held = cl.try_lock_file(self.root / LOCKS / "held.lock")
        self.assertIsNotNone(held)
        try:
            self.run_targets("agent-dispatch-locks")
        finally:
            cl.release_lock(held)
        self.assertTrue(self.exists(f"{LOCKS}/held.lock"))

    def test_locked_memory_context_group_stays(self) -> None:
        env = f"{CONTEXT}/claude"
        for name in (f"{KEY_C}.json", f"{KEY_C}-stop.json", f"{KEY_C}.lock"):
            self.put(f"{env}/{name}", 40 * DAY)
        held = cl.try_lock_file(self.root / env / f"{KEY_C}.lock")
        self.assertIsNotNone(held)
        try:
            self.run_targets("memory-context")
        finally:
            cl.release_lock(held)
        for name in (f"{KEY_C}.json", f"{KEY_C}-stop.json", f"{KEY_C}.lock"):
            self.assertTrue(self.exists(f"{env}/{name}"), name)

    def _touch_after_lock(self, lock_name: str, touch_rel: str) -> None:
        real = cl.try_lock_file

        def wrapper(path):
            stream = real(path)
            if stream is not None and Path(path).name == lock_name:
                os.utime(self.root / touch_rel, (NOW, NOW))  # 取得後に使用された（期限内へ戻る）
            return stream

        self.touched = mock.patch.object(cl, "try_lock_file", wrapper)

    def test_unit_reused_after_lock_is_not_deleted_compact_plus(self) -> None:
        self.put(f"{COMPACT}/claude/threads/t1/.lock", 40 * DAY)
        self.put(f"{COMPACT}/claude/threads/t1/state.md", 40 * DAY)
        self._touch_after_lock(".lock", f"{COMPACT}/claude/threads/t1/state.md")
        with self.touched:
            result = self.run_targets("compact-plus")
        self.assertEqual(result.code, 0, result.err)
        self.assertTrue(self.exists(f"{COMPACT}/claude/threads/t1/state.md"))

    def test_unit_reused_after_lock_is_not_deleted_history(self) -> None:
        self.put(f"{HISTORY}/2025/01/p2/claude/t.md", 40 * DAY)
        self.put(f"{LOCKS}/p2.lock", 40 * DAY)
        self._touch_after_lock("p2.lock", f"{HISTORY}/2025/01/p2/claude/t.md")
        with self.touched:
            result = self.run_targets("agent-dispatch-history")
        self.assertEqual(result.code, 0, result.err)
        self.assertTrue(self.exists(f"{HISTORY}/2025/01/p2/claude/t.md"))

    def test_orphan_lock_is_rechecked_after_acquiring_the_lock(self) -> None:
        self.put(f"{LOCKS}/late.lock", 40 * DAY)
        real = cl.try_lock_file

        def wrapper(path):
            stream = real(path)
            if stream is not None and Path(path).name == "late.lock":
                self.put(f"{HISTORY}/2025/01/late/a.md", 1 * DAY)  # 取得後に履歴フォルダが作られた
            return stream

        with mock.patch.object(cl, "try_lock_file", wrapper):
            result = self.run_targets("agent-dispatch-locks")
        self.assertEqual(result.code, 0, result.err)
        self.assertTrue(self.exists(f"{LOCKS}/late.lock"), "ロック取得後に対応フォルダが現れたら削除しない")
        again = self.run_targets("agent-dispatch-locks")
        self.assertEqual(again.code, 0, again.err)
        self.assertTrue(self.exists(f"{LOCKS}/late.lock"))

    @unittest.skipUnless(os.name == "nt", "Windows 専用: 開いたままのファイルの削除は PermissionError になる（F14）")
    def test_windows_open_file_stays_and_exit_is_zero(self) -> None:
        for name in ("state.md", "checkpoint.json", "backups/1.jsonl"):
            self.put(f"{COMPACT}/claude/threads/t1/{name}", 40 * DAY)
        self.put(f"{COMPACT}/claude/threads/t2/state.md", 40 * DAY)
        held = open(self.root / COMPACT / "claude/threads/t1/state.md", "rb")
        try:
            result = self.run_targets("compact-plus")
            self.assertEqual(result.code, 0, result.err)
            self.assertTrue(self.exists(f"{COMPACT}/claude/threads/t1/state.md"), "開いたままのファイルは残る")
            self.assertTrue(self.exists(f"{COMPACT}/claude/threads/t1"))
            self.assertFalse(self.exists(f"{COMPACT}/claude/threads/t2"), "他の単位は処理が続く")
            self.assertIn("一部を削除できませんでした", result.out)
        finally:
            held.close()
        again = self.run_targets("compact-plus")
        self.assertEqual(again.code, 0, again.err)
        self.assertFalse(self.exists(f"{COMPACT}/claude/threads/t1"), "次回以降に削除される")


# ------------------------------------------------------------ Hook・手動・間引き
class ModeTests(CleanupBase):
    def test_hook_is_silent_exits_zero_and_reports_one_stderr_line(self) -> None:
        self.enable()
        self.put(f"{REQUESTS}/old.txt", 5 * DAY)
        result = self.run_cleanup("--hook", "--env", "claude")
        self.assertEqual((result.code, result.out), (0, ""))
        self.assertEqual(result.err.strip(), "cleanup: deleted 1, skipped 0")
        self.assertFalse(self.exists(f"{REQUESTS}/old.txt"))
        marker = self.marker()
        self.assertEqual(marker["last_env"], "claude")
        self.assertIn("last_run", marker)
        self.assertEqual(marker["cursor"], 0)

    def test_hook_without_deletions_prints_nothing(self) -> None:
        self.enable()
        result = self.run_cleanup("--hook", "--env", "codex")
        self.assertEqual((result.code, result.out, result.err), (0, "", ""))

    def test_hook_exits_zero_on_broken_config_and_bad_arguments_but_manual_exits_one(self) -> None:
        (self.root / ".harness/config/cleanup.toml").write_text("not = [valid", encoding="utf-8")
        hook = self.run_cleanup("--hook")
        self.assertEqual((hook.code, hook.out), (0, ""))
        self.assertIn("cleanup:", hook.err)
        self.assertEqual(self.run_cleanup("--hook", "--bogus").code, 0)
        manual = self.run_cleanup("--force")
        self.assertEqual(manual.code, 1)

    def test_unknown_target_exits_one_for_manual_run(self) -> None:
        result = self.run_cleanup("--force", "--target", "no-such-target")
        self.assertEqual(result.code, 1)
        self.assertIn("no-such-target", result.err)

    def test_interval_throttle_and_force(self) -> None:
        self.enable()
        self.put(f"{REQUESTS}/first.txt", 5 * DAY)
        self.assertEqual(self.run_cleanup("--hook", "--env", "claude").code, 0)
        self.assertFalse(self.exists(f"{REQUESTS}/first.txt"))
        self.put(f"{REQUESTS}/second.txt", 5 * DAY)
        throttled = self.run_cleanup("--hook", "--env", "claude", now=NOW + 60)
        self.assertEqual((throttled.code, throttled.out, throttled.err), (0, "", ""))
        self.assertTrue(self.exists(f"{REQUESTS}/second.txt"), "24時間未満は何もしない")
        forced = self.run_cleanup("--hook", "--env", "claude", "--force", now=NOW + 60)
        self.assertEqual(forced.code, 0)
        self.assertFalse(self.exists(f"{REQUESTS}/second.txt"), "--force は間引きを無視する")
        self.put(f"{REQUESTS}/third.txt", 5 * DAY)
        later = self.run_cleanup("--hook", "--env", "claude", now=NOW + 25 * 3600)
        self.assertEqual(later.code, 0)
        self.assertFalse(self.exists(f"{REQUESTS}/third.txt"), "interval_hours を過ぎれば走る")

    def test_manual_run_message_when_throttled(self) -> None:
        self.put(f"{REQUESTS}/a.txt", 5 * DAY)
        self.run_cleanup()  # 手動実行も間引きの対象（マーカーを更新する）
        self.put(f"{REQUESTS}/b.txt", 5 * DAY)
        result = self.run_cleanup(now=NOW + 60)
        self.assertEqual(result.code, 0)
        self.assertIn("何もしません", result.out)
        self.assertTrue(self.exists(f"{REQUESTS}/b.txt"))

    def test_dry_run_deletes_nothing_ignores_throttle_and_writes_no_state(self) -> None:
        self.put(f"{REQUESTS}/old.txt", 5 * DAY)
        self.put(f"{COMPACT}/claude/threads/t1/state.md", 40 * DAY)
        result = self.run_cleanup("--dry-run")
        self.assertEqual(result.code, 0, result.err)
        self.assertIn(f"候補: {REQUESTS}/old.txt", result.out)
        self.assertTrue(self.exists(f"{REQUESTS}/old.txt"))
        self.assertTrue(self.exists(f"{COMPACT}/claude/threads/t1/state.md"))
        self.assertFalse(self.exists(f"{RESULTS}/.cleanup-lock"))
        self.assertFalse(self.exists(MARKER))
        # 間引き中でも --dry-run は候補を出す
        (self.root / RESULTS).mkdir(parents=True, exist_ok=True)
        (self.root / MARKER).write_text(json.dumps({"last_run": cl._iso(NOW), "last_attempt": cl._iso(NOW)}), encoding="utf-8")
        again = self.run_cleanup("--dry-run", now=NOW + 60)
        self.assertIn(f"候補: {REQUESTS}/old.txt", again.out)

    def test_enabled_false_hook_updates_only_attempt_and_env(self) -> None:
        self.enable(False)
        self.put(f"{REQUESTS}/old.txt", 5 * DAY)
        result = self.run_cleanup("--hook", "--env", "codex")
        self.assertEqual((result.code, result.out), (0, ""))
        self.assertTrue(self.exists(f"{REQUESTS}/old.txt"))
        marker = self.marker()
        self.assertEqual(marker["last_env"], "codex")
        self.assertIn("last_attempt", marker)
        self.assertNotIn("last_run", marker)
        dry = self.run_cleanup("--dry-run", "--force")
        self.assertIn(f"候補: {REQUESTS}/old.txt", dry.out, "手動の --dry-run は enabled を無視する")
        self.run_cleanup("--force")
        self.assertFalse(self.exists(f"{REQUESTS}/old.txt"), "手動実行は enabled = false でも削除する")

    def test_last_env_records_manual_and_given_names(self) -> None:
        self.run_cleanup("--force")
        self.assertEqual(self.marker()["last_env"], "manual")
        self.run_cleanup("--force", "--env", "antigravity")
        self.assertEqual(self.marker()["last_env"], "antigravity")

    def test_partial_target_run_does_not_update_marker(self) -> None:
        self.put(f"{REQUESTS}/old.txt", 5 * DAY)
        self.run_targets("agent-dispatch-requests")
        self.assertFalse(self.exists(f"{REQUESTS}/old.txt"))
        self.assertFalse(self.exists(MARKER))

    def test_concurrent_cleanup_lock_stops_the_run(self) -> None:
        self.put(f"{REQUESTS}/old.txt", 5 * DAY)
        (self.root / RESULTS).mkdir(parents=True, exist_ok=True)
        held = cl.try_lock_file(self.root / RESULTS / ".cleanup-lock")
        self.assertIsNotNone(held)
        try:
            result = self.run_cleanup("--force")
        finally:
            cl.release_lock(held)
        self.assertEqual(result.code, 0)
        self.assertIn("別の掃除が実行中", result.out)
        self.assertTrue(self.exists(f"{REQUESTS}/old.txt"))
        self.assertFalse(self.exists(MARKER))


# ------------------------------------------------------------ 時間上限と巡回
class TimeBudgetTests(CleanupBase):
    def _run_with_clock(self, jump_after_first: bool, now: float, *argv: str) -> tuple[Result, list[str]]:
        clock = [0.0]
        processed: list[str] = []
        real = cl.process_target

        def wrapper(ctx, name, target, default_days):
            result = real(ctx, name, target, default_days)
            processed.append(name)
            if jump_after_first and len(processed) == 1:
                clock[0] += 100.0  # 時間上限（4秒）を超える
            return result

        with mock.patch.object(cl, "_monotonic", lambda: clock[0]), mock.patch.object(cl, "process_target", wrapper):
            return self.run_cleanup(*argv, now=now), processed

    def test_truncation_keeps_last_run_advances_cursor_and_resumes(self) -> None:
        self.enable()
        names = self.target_names()
        first, done = self._run_with_clock(True, NOW, "--hook", "--env", "codex")
        self.assertEqual(first.code, 0, first.err)
        self.assertEqual(done, [names[0]])
        marker = self.marker()
        self.assertNotIn("last_run", marker, "打ち切りでは last_run を更新しない")
        self.assertIn("last_attempt", marker)
        self.assertEqual(marker["cursor"], 1)
        self.assertEqual(marker["last_env"], "codex")

        throttled, done = self._run_with_clock(False, NOW + 60, "--hook", "--env", "codex")
        self.assertEqual((throttled.code, done), (0, []), "last_attempt から1時間未満は何もしない")

        resumed, done = self._run_with_clock(False, NOW + 2 * 3600, "--hook", "--env", "codex")
        self.assertEqual(resumed.code, 0, resumed.err)
        self.assertEqual(done[0], names[1], "前回の続きの対象から処理する")
        self.assertEqual(sorted(done), sorted(names))
        marker = self.marker()
        self.assertIn("last_run", marker, "完走すれば last_run を更新する")
        self.assertEqual(marker["cursor"], 0)

    def test_manual_run_reports_truncation(self) -> None:
        result, done = self._run_with_clock(True, NOW, "--force")
        self.assertEqual(result.code, 0)
        self.assertEqual(len(done), 1)
        self.assertIn("時間上限で打ち切りました", result.out)


class HookGuaranteeTests(CleanupBase):
    """--hook は何が起きても終了コード 0・標準出力なし（SessionStart を妨げない）。"""

    def test_base_exceptions_and_system_exit_in_hook_exit_zero(self) -> None:
        for error in (KeyboardInterrupt(), SystemExit(3), RuntimeError("boom"), MemoryError()):
            with self.subTest(error=type(error).__name__):
                with mock.patch.object(cl, "execute", side_effect=error):
                    result = self.run_cleanup("--hook", "--env", "claude", "--force")
                self.assertEqual((result.code, result.out), (0, ""))

    def test_manual_run_keeps_exit_codes_for_failures(self) -> None:
        with mock.patch.object(cl, "execute", side_effect=RuntimeError("boom")):
            self.assertEqual(self.run_cleanup("--force").code, 1)
        with mock.patch.object(cl, "execute", side_effect=KeyboardInterrupt()), self.assertRaises(KeyboardInterrupt):
            self.run_cleanup("--force")
        self.assertEqual(self.run_cleanup("--bogus").code, 2)

    def test_hook_with_unusable_root_or_help_exits_zero_without_stdout(self) -> None:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cl.main(["--hook", "--root", "bad\0root"])
        self.assertEqual((code, out.getvalue()), (0, ""))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = cl.main(["--hook", "--help"])
        self.assertEqual((code, out.getvalue()), (0, ""), "--help の出力も標準出力に出さない")

    def test_hook_stderr_survives_unencodable_error_text(self) -> None:
        raw = io.BytesIO()
        stream = io.TextIOWrapper(raw, encoding="ascii", errors="strict", write_through=True)
        with mock.patch.object(cl, "execute", side_effect=RuntimeError("bad \udcff name \u3042")):
            with contextlib.redirect_stderr(stream), contextlib.redirect_stdout(io.StringIO()):
                code = cl.main(["--hook", "--env", "claude"])
        stream.flush()
        self.assertEqual(code, 0)
        self.assertIn(b"\\udcff", raw.getvalue(), "エンコードできない文字は backslashreplace で出力する")

    def test_corrupt_marker_is_reinitialized_and_exits_zero(self) -> None:
        self.enable()
        cases = {
            "invalid json": b"{not json",
            "invalid utf-8": b"\xff\xfe\x00garbage",
            "json list": b"[1, 2]",
            "wrong types": json.dumps({"last_run": 123, "last_attempt": ["x"], "cursor": "3", "last_env": 5}).encode(),
            "bad dates": json.dumps({"last_run": "yesterday", "last_attempt": "9999-99-99", "cursor": -1}).encode(),
            "huge cursor": json.dumps({"cursor": 10**30, "last_run": None}).encode(),
        }
        for label, payload in cases.items():
            with self.subTest(label=label):
                self.put(f"{REQUESTS}/old.txt", 5 * DAY)
                (self.root / RESULTS).mkdir(parents=True, exist_ok=True)
                (self.root / MARKER).write_bytes(payload)
                result = self.run_cleanup("--hook", "--env", "codex")
                self.assertEqual((result.code, result.out), (0, ""), result.err)
                self.assertFalse(self.exists(f"{REQUESTS}/old.txt"), "壊れたマーカーは無いものとして扱い、通常どおり実行する")
                marker = self.marker()
                self.assertEqual((marker["last_env"], marker["cursor"]), ("codex", 0))
                self.assertIn("last_run", marker)

    def test_marker_that_cannot_be_written_still_exits_zero(self) -> None:
        self.enable()
        (self.root / MARKER).mkdir(parents=True)  # マーカーのパスがフォルダ
        result = self.run_cleanup("--hook", "--env", "claude")
        self.assertEqual((result.code, result.out), (0, ""))


class TimeLimitTests(CleanupBase):
    def test_scan_expand_and_orphan_stop_when_told_to(self) -> None:
        self.put(f"{COMPACT}/claude/threads/t1/a.txt", 40 * DAY)
        scan = cl.scan_tree(self.root / COMPACT, lambda: True)
        self.assertTrue(scan.aborted)
        self.assertFalse(cl.scan_tree(self.root / COMPACT).aborted)
        self.assertEqual(list(cl.expand_pattern(self.root / COMPACT, ["*", "threads", "*"], [], lambda: True)), [])
        self.assertEqual(len(list(cl.expand_pattern(self.root / COMPACT, ["*", "threads", "*"], []))), 1)
        unit = cl.Unit("file", self.root / LOCKS / "x.lock", "x.lock")
        target = {"orphan_unless_exists": "[0-9][0-9][0-9][0-9]/[0-9][0-9]/{stem}"}
        base = self.root / LOCKS
        base.mkdir(parents=True, exist_ok=True)
        self.assertFalse(cl.orphan_exists(base, target, unit))
        self.assertTrue(cl.orphan_exists(base, target, unit, lambda: True), "打ち切られたら『ある』扱い（ロックを残す）")

    def test_expired_budget_stops_before_any_deletion(self) -> None:
        self.put(f"{REQUESTS}/old.txt", 5 * DAY)
        target = cl.load_harness().load_cleanup_config(self.root)["targets"]["agent-dispatch-requests"]
        ctx = cl.Context(root=self.root, now=NOW, deadline=cl._monotonic() - 1, dry_run=False)
        res = cl.process_target(ctx, "agent-dispatch-requests", target, 30)
        self.assertTrue(res.truncated)
        self.assertEqual(res.deleted, 0)
        self.assertTrue(self.exists(f"{REQUESTS}/old.txt"))

    def test_scan_cut_short_after_the_lock_keeps_the_unit(self) -> None:
        for name in (".lock", "state.md", "backups/1.jsonl"):
            self.put(f"{COMPACT}/claude/threads/t1/{name}", 40 * DAY)
        real = cl.scan_tree
        calls = []

        def scan(path, stop=None):
            calls.append(path)
            return cl.TreeScan(mtime=NOW - 40 * DAY, aborted=True) if len(calls) >= 2 else real(path, stop)

        with mock.patch.object(cl, "scan_tree", scan):
            result = self.run_targets("compact-plus")
        self.assertEqual(result.code, 0, result.err)
        self.assertGreaterEqual(len(calls), 2)
        for name in (".lock", "state.md", "backups/1.jsonl"):
            self.assertTrue(self.exists(f"{COMPACT}/claude/threads/t1/{name}"), name)
        self.assertIn("時間上限のため走査を中断しました", result.out)


if __name__ == "__main__":
    unittest.main()
