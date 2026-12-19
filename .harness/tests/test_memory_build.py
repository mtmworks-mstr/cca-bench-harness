"""Generation of the memory index files from long-term records (all in a temporary tree)."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / ".harness" / "scripts"))
import harness  # noqa: E402

SKILL = "../../../.agents/skills/{}/SKILL.md"


def v1(title: str, state: str = "有効", skill_line: str = "") -> str:
    return f"---\nschema_version: 1\nid: m-x\n---\n\n# {title}\n\n{skill_line}\n- 状態：{state}\n"


def v2(title: str, skills: str = "[]", summary: str = "", state: str = "有効") -> str:
    return (
        f"---\nschema_version: 2\nid: m-x\ncreated_at: 2026-11-21\nrelated_skills: {skills}\ntitle: {title}\nsummary: {summary}\n---\n\n"
        f"# 別の見出し\n\n- 状態：{state}\n"
    )


class Tree(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.memory = self.root / ".harness/state/memory"

    def put(self, relative: str, text: str) -> Path:
        path = self.memory / "long-term" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def build(self, **kw):
        return harness.memory_build(self.root, **kw)

    def read(self, relative: str) -> str:
        return (self.memory / relative).read_text(encoding="utf-8")

    def link_targets(self, relative: str, section: str | None = None) -> set[Path]:
        """Resolved link targets of a generated file, or of one `### section` of it."""
        text = self.read(relative)
        if section is not None:
            lines, inside = [], False
            for line in text.splitlines():
                if line.startswith("#"):
                    inside = line.strip() == f"### {section}"
                    continue
                if inside:
                    lines.append(line)
            text = "\n".join(lines)
        return harness._memory_links(text.splitlines(), (self.memory / relative).parent)

    def sample(self) -> None:
        self.put("a.md", v1("A", skill_line=f"- 関連 Skill: [delegate-implement]({SKILL.format('delegate-implement')})"))
        self.put("2026/11/b.md", v1("B", "見直し必要", f"- 関連Skill：[delegate-implement]({SKILL.format('delegate-implement')})、[delegate-verify]({SKILL.format('delegate-verify')})"))
        self.put("c.md", v1("C", skill_line="- 関連 Skill：共通（Skill 基盤全般）"))
        self.put("r.md", v1("R", "反映済み。確認・更新日：2026-11-14", f"- 関連 Skill: [delegate-verify]({SKILL.format('delegate-verify')})") + "- 反映先：[規約](../../../x.md)\n- 再発：2026-11-20 [中期](s.md)\n")
        self.put("x.md", v1("X", "失効"))
        self.put("u.md", "# U\n\n状態の記載なし\n")


class GenerationTests(Tree):
    def test_index_has_only_active_records_and_memory_has_all(self) -> None:
        self.sample()
        self.assertEqual("built", self.build()[0])
        index, memory = self.read("index.md"), self.read("MEMORY.md")
        for title in ("A", "B", "C"):
            self.assertIn(f"[{title}](long-term/", index)
        for title in ("R", "X", "U"):
            self.assertNotIn(f"[{title}](", index)
            self.assertIn(f"[{title}](long-term/", memory)
        self.assertIn("## 反映済み\n\n- [R](long-term/r.md) 反映先：規約。再発：1 回", memory)
        self.assertIn("## 失効\n\n- [X](long-term/x.md)", memory)
        self.assertIn("## 状態不明\n\n- [U](long-term/u.md)", memory)
        self.assertIn("## 関連 Skill なし\n\n- [C](long-term/c.md)", index)

    def test_records_are_listed_under_every_related_skill(self) -> None:
        self.sample()
        warnings = self.build()[1]
        self.assertTrue(any("状態を取り出せません" in item and "u.md" in item for item in warnings))
        self.assertEqual({self.memory / "long-term/a.md", self.memory / "long-term/2026/11/b.md"}, self.link_targets("index.md", "delegate-implement"))
        self.assertEqual({self.memory / "long-term/2026/11/b.md"}, self.link_targets("index.md", "delegate-verify"))

    def test_skill_files_match_index_sections_after_resolving_links(self) -> None:
        self.sample()
        self.build()
        for name in ("delegate-implement", "delegate-verify"):
            self.assertEqual(self.link_targets("index.md", name), self.link_targets(f"index/{name}.md"))
            for target in self.link_targets(f"index/{name}.md"):
                self.assertTrue(target.is_file())

    def test_removing_a_skill_removes_the_record_and_then_the_file(self) -> None:
        self.sample()
        self.build()
        self.put("2026/11/b.md", v1("B", "見直し必要", f"- 関連Skill：[delegate-implement]({SKILL.format('delegate-implement')})"))
        self.build()
        self.assertFalse((self.memory / "index/delegate-verify.md").exists())  # r.md is reflected, so no active record is left
        self.assertTrue((self.memory / "index/delegate-implement.md").is_file())

    def test_output_is_deterministic(self) -> None:
        self.sample()
        self.build()
        first = {p.relative_to(self.memory).as_posix(): p.read_bytes() for p in self.memory.rglob("*") if p.is_file() and "long-term" not in p.parts and p.name != ".build-state.json" and "context" not in p.relative_to(self.memory).parts}
        for path in (self.memory / "long-term").rglob("*.md"):
            os.utime(path, (1, 1))
        self.build(force=True)
        second = {p.relative_to(self.memory).as_posix(): p.read_bytes() for p in self.memory.rglob("*") if p.is_file() and "long-term" not in p.parts and p.name != ".build-state.json" and "context" not in p.relative_to(self.memory).parts}
        self.assertEqual(first, second)
        self.assertNotIn(b"\r", b"".join(first.values()))

    def test_entries_use_title_link_and_optional_summary(self) -> None:
        self.put("a.md", v2("題名A", "[delegate-review]", "どの作業のときに読むか"))
        self.put("b.md", v2("題名B", "[delegate-review]"))
        self.build()
        index = self.read("index.md")
        self.assertIn("- [題名A](long-term/a.md) どの作業のときに読むか\n", index)
        self.assertIn("- [題名B](long-term/b.md)\n", index)
        self.assertIn("- [題名A](../long-term/a.md) どの作業のときに読むか\n", self.read("index/delegate-review.md"))

    def test_v2_front_matter_wins_and_v1_is_read_from_the_body(self) -> None:
        self.put("new.md", v2("新しい題名", "[delegate-review, yeet]"))
        self.put("old.md", v1("旧い題名", skill_line=f"- 関連 Skill: [yeet]({SKILL.format('yeet')})"))
        warnings = self.build()[1]
        self.assertEqual(self.link_targets("index.md", "yeet"), {self.memory / "long-term/new.md", self.memory / "long-term/old.md"})
        self.assertIn("[新しい題名]", self.read("index/delegate-review.md"))
        self.assertTrue(any("v1 記録が 1 件" in item for item in warnings))

    def test_related_skill_line_forms(self) -> None:
        link = lambda name: f"[{name}]({SKILL.format(name)})"  # noqa: E731
        cases = [
            (f"- 関連 Skill: {link('yeet')}", ["yeet"]),
            (f"- 関連Skill：{link('yeet')}、{link('delegate-review')}", ["yeet", "delegate-review"]),
            (f"- 関連 Skill：{link('yeet')}", ["yeet"]),
            ("- 関連 Skill：共通（Skill 基盤全般）", []),
            (f"- 関連Skill：共通（Skill 基盤全般）。今回の観測は {link('repository-memory')}", []),
            (f"- 関連Skill：{link('repository-memory')}（改善）。関連：{link('delegate-review')}", ["repository-memory"]),
            (f"- 関連 Skill：共通（Skill 基盤全般）。{link('a-skill')}、{link('b-skill')}", ["a-skill", "b-skill"]),
            ("- 関連 Skill: 対象なし（関連なしを確認）", []),
            ("本文に関連 Skill の記載なし", []),
        ]
        for line, expected in cases:
            with self.subTest(line=line):
                self.assertEqual(expected, harness._memory_skills_from_line(["# T", "", line]))

    def test_title_with_brackets_and_path_with_space_keep_links_valid(self) -> None:
        self.put("a b/[x].md", v2("題名 [角括弧]", "[yeet]"))
        self.build()
        self.assertIn("［角括弧］", self.read("index.md"))
        for target in self.link_targets("index/yeet.md"):
            self.assertTrue(target.is_file(), target)

    def test_broken_front_matter_and_unreadable_records_do_not_stop_generation(self) -> None:
        self.put("a.md", "---\nid: m-a\n# 壊れた\n\n- 状態：有効\n")
        self.put("b.md", "---\nschema_version: 2\nbad line\n---\n\n# B\n\n- 状態：有効\n")
        (self.memory / "long-term/c.md").write_bytes(b"\xff\xfe\x00bad")
        warnings = self.build()[1]
        self.assertTrue(any("c.md" in item and "読み取れません" in item for item in warnings))
        self.assertTrue(any("b.md" in item and "解釈できない" in item for item in warnings))
        self.assertIn("[B](long-term/b.md)", self.read("MEMORY.md"))

    def test_no_memory_folder_is_skipped_and_empty_long_term_is_built(self) -> None:
        self.assertEqual(("skipped", []), self.build())
        self.assertFalse(self.memory.exists())
        self.memory.mkdir(parents=True)
        self.assertEqual("built", self.build()[0])
        self.assertIn("有効・見直し必要の記録はありません", self.read("index.md"))
        self.assertIn("## 反映済み\n\n該当なし。", self.read("MEMORY.md"))

    def test_digest_and_overflow_text(self) -> None:
        for i in range(30):
            self.put(f"s{i}.md", v2(f"題名{i}", "[delegate-implement]" if i % 2 else "[yeet]"))
            self.put(f"f{i}.md", v2(f"関連なし{i}"))
        self.build()
        counts, free = harness.memory_digest(self.read("index.md"))
        self.assertEqual([("delegate-implement", 15), ("yeet", 15)], counts)
        self.assertEqual(30, len(free))
        text = harness.memory_overflow_text(self.read("index.md"), 10000)
        self.assertIn("- delegate-implement（15件）: .harness/state/memory/index/delegate-implement.md", text)
        self.assertIn("作業で使う Skill のファイルを読んでください", text)
        self.assertEqual(30, text.count("](long-term/f"))
        short = harness.memory_overflow_text(self.read("index.md"), 900)
        self.assertLess(len(short), 900)
        self.assertIn("他 ", short)
        self.assertIn("（15件）", short)


class FingerprintTests(Tree):
    def mtime(self, relative: str) -> int:
        return (self.memory / relative).stat().st_mtime_ns

    def test_unchanged_inputs_do_not_rewrite_anything(self) -> None:
        self.sample()
        self.build()
        before = {p: p.stat().st_mtime_ns for p in self.memory.rglob("*") if p.is_file() and "long-term" not in p.parts}
        self.assertEqual("fresh", self.build()[0])
        self.assertEqual(before, {p: p.stat().st_mtime_ns for p in before})

    def test_stat_check_is_decided_before_hashing(self) -> None:
        self.sample()
        self.build()
        with mock.patch.object(harness, "_memory_content_fingerprint", side_effect=AssertionError("hashed")):
            self.assertEqual("fresh", self.build()[0])

    def test_file_with_an_old_mtime_arriving_by_checkout_rebuilds(self) -> None:
        self.sample()
        self.build()
        path = self.put("new.md", v2("チェックアウトで来た記録", "[yeet]"))
        os.utime(path, (1, 1))
        self.assertEqual("built", self.build()[0])
        self.assertIn("チェックアウトで来た記録", self.read("index/yeet.md"))

    def test_deleted_record_rebuilds(self) -> None:
        self.sample()
        self.build()
        (self.memory / "long-term/a.md").unlink()
        self.assertEqual("built", self.build()[0])
        self.assertNotIn("[A]", self.read("index.md"))

    def test_deleted_generated_file_rebuilds(self) -> None:
        self.sample()
        self.build()
        for name in ("index.md", "MEMORY.md", "index/delegate-verify.md", ".build-state.json"):
            with self.subTest(name=name):
                (self.memory / name).unlink()
                self.assertEqual("built", self.build()[0])
                self.assertTrue((self.memory / name).is_file())

    def test_rewrite_keeping_size_and_mtime_needs_force(self) -> None:
        """A rewrite that keeps size and mtime is not detected by the stat check (known limit); --force rebuilds."""
        self.sample()
        self.build()
        path = self.memory / "long-term/c.md"
        info = path.stat()
        path.write_text(path.read_text(encoding="utf-8").replace("# C", "# D"), encoding="utf-8")
        os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
        self.assertEqual("fresh", self.build()[0])
        self.assertEqual("built", self.build(force=True)[0])
        self.assertIn("[D]", self.read("index.md"))

    def test_touched_but_identical_content_only_refreshes_the_state(self) -> None:
        self.sample()
        self.build()
        index_mtime = self.mtime("index.md")
        for path in (self.memory / "long-term").rglob("*.md"):
            os.utime(path, (5, 5))
        self.assertEqual("fresh", self.build()[0])
        self.assertEqual(index_mtime, self.mtime("index.md"))
        with mock.patch.object(harness, "_memory_content_fingerprint", side_effect=AssertionError("hashed")):
            self.assertEqual("fresh", self.build()[0])

    def test_generator_version_change_rebuilds_everything(self) -> None:
        self.sample()
        self.build()
        with mock.patch.object(harness, "MEMORY_GENERATOR_VERSION", "2"):
            self.assertEqual("built", self.build()[0])
            self.assertEqual("fresh", self.build()[0])
        self.assertEqual("built", self.build()[0])


class WriteOrderAndFailureTests(Tree):
    def test_write_order_and_stale_file_removal(self) -> None:
        self.sample()
        self.build()
        (self.memory / "index/old-skill.md").write_text("# stale\n", encoding="utf-8")
        self.put("n.md", v1("N", skill_line=f"- 関連 Skill: [yeet]({SKILL.format('yeet')})"))
        order, stale_present = [], {}
        real = harness._memory_write

        def spy(path, text):
            relative = path.relative_to(self.memory).as_posix()
            order.append(relative)
            stale_present[relative] = (self.memory / "index/old-skill.md").exists()
            real(path, text)

        with mock.patch.object(harness, "_memory_write", spy):
            self.build()
        self.assertEqual(["index/yeet.md", "index.md", "MEMORY.md", ".build-state.json"], order[-4:])
        self.assertTrue(stale_present["index.md"])  # removed only after index.md is written
        self.assertFalse(stale_present["MEMORY.md"])
        self.assertFalse((self.memory / "index/old-skill.md").exists())

    def test_interrupted_build_is_redone_because_the_fingerprint_is_written_last(self) -> None:
        self.sample()
        self.build()
        self.put("n.md", v1("N", skill_line=f"- 関連 Skill: [yeet]({SKILL.format('yeet')})"))
        real = harness._memory_write

        def failing(path, text):
            if path.name == "MEMORY.md":
                raise PermissionError("read by another process")
            real(path, text)

        with mock.patch.object(harness, "_memory_write", failing), self.assertRaises(PermissionError):
            self.build()
        self.assertEqual("built", self.build()[0])
        self.assertIn("[N]", self.read("MEMORY.md"))

    def test_no_directory_is_replaced_as_a_whole(self) -> None:
        """os.replace is used on files only (a non-empty directory target raises PermissionError on Windows)."""
        self.sample()
        calls = []
        real = os.replace
        with mock.patch("os.replace", lambda a, b: (calls.append((a, b)), real(a, b))[1]):
            self.build()
            self.put("n.md", v1("N"))
            self.build()
        self.assertTrue(calls)
        self.assertTrue(all(not Path(target).is_dir() for _, target in calls))

    def test_links_are_checked_before_anything_is_written(self) -> None:
        self.sample()
        with mock.patch.object(harness, "_memory_missing_links", return_value=["index.md → long-term/gone.md"]):
            with self.assertRaises(harness.MemoryBuildError):
                self.build()
        self.assertFalse((self.memory / "index.md").exists())

    def test_lock_location_contention_and_release(self) -> None:
        self.sample()
        expected = self.memory / "context" / "memory-build.lock"
        self.assertEqual(expected, self.root / harness.MEMORY_LOCK)
        with harness._memory_lock(expected, 0) as taken:
            self.assertTrue(taken)
            self.assertTrue(expected.exists())
            self.assertEqual("busy", self.build()[0])
        self.assertEqual("built", self.build()[0])
    def test_busy_lock_leaves_existing_files_alone(self) -> None:
        self.sample()
        self.build()
        self.put("n.md", v1("N"))
        with harness._memory_lock(self.root / harness.MEMORY_LOCK, 0) as taken:
            self.assertTrue(taken)
            self.assertEqual(("busy", []), self.build())
        self.assertNotIn("[N]", self.read("MEMORY.md"))
        self.assertEqual("built", self.build()[0])

    def test_concurrent_builds_leave_a_consistent_set(self) -> None:
        self.sample()
        code = (
            "import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); import harness\n"
            "print(harness.memory_build(Path(sys.argv[2]), force=True, wait=30)[0])"
        )
        argv = [sys.executable, "-X", "utf8", "-c", code, str(ROOT / ".harness/scripts"), str(self.root)]
        procs = [subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8") for _ in range(6)]
        results = [(p.communicate(timeout=120), p.returncode) for p in procs]
        for (out, err), code_ in results:
            self.assertEqual(0, code_, err)
        statuses = [out.strip() for (out, _), _ in results]
        self.assertEqual({"built"}, set(statuses))  # each waited for the lock and rebuilt (force) one after another
        state = harness._memory_state_read(self.memory)
        self.assertEqual("stat", harness._memory_freshness(self.memory))
        self.assertEqual(sorted(state["files"]), sorted(f"index/{p.name}" for p in (self.memory / "index").glob("*.md")))
        records, _ = harness._memory_load(self.memory, harness._memory_inputs(self.memory))
        expected, _ = harness.generate_memory(records)
        for rel, text in expected.items():
            self.assertEqual(text, (self.memory / rel).read_text(encoding="utf-8-sig"), rel)
        self.assertEqual([], [p.name for p in self.memory.rglob(".tmp-*")])

    def test_second_process_does_not_wait_when_not_asked_to(self) -> None:
        self.sample()
        started = time.monotonic()
        with harness._memory_lock(self.root / harness.MEMORY_LOCK, 0):
            self.assertEqual("busy", self.build()[0])
        self.assertLess(time.monotonic() - started, 5)


class ScaleTests(Tree):
    """Scale checks: I/O counts run by default; the wall-clock run is opt-in with HARNESS_SCALE_TESTS=1 (it varies with machine load)."""

    @staticmethod
    def populate(root: Path, count: int) -> None:
        for i in range(count):
            path = root / ".harness/state/memory/long-term" / f"{2026 + i % 3}/{1 + i % 12:02d}/m-{i:06d}.md"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(v2(f"題名{i}", f"[skill-{i % 7}]", "要約"), encoding="utf-8")

    @staticmethod
    def count_io(root: Path, **kw) -> tuple[str, int, int]:
        """Run memory_build; return (status, reads of long-term records, os.fsync calls)."""
        original = Path.read_bytes
        reads = 0

        def counting(path: Path) -> bytes:
            nonlocal reads
            if "long-term" in path.parts:  # the write-side comparison reads index/ etc. and is not counted
                reads += 1
            return original(path)

        with mock.patch.object(Path, "read_bytes", counting), mock.patch("os.fsync", wraps=os.fsync) as fsync:
            status = harness.memory_build(root, **kw)[0]
        return status, reads, fsync.call_count

    def test_io_counts_scale_with_record_count(self) -> None:
        # Measured: first build reads each record once and fsyncs 10 files (7 skill indexes + index.md + MEMORY.md + state);
        # a fresh rerun reads and fsyncs nothing; force=True re-reads every record but writes nothing (same content).
        # Update these if harness.py generation changes on purpose.
        fsyncs = []
        for count in (200, 400):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                self.populate(root, count)
                first = self.count_io(root)
                self.assertEqual(("built", count), first[:2], f"first build, {count} records")
                fsyncs.append(first[2])
                self.assertEqual(("fresh", 0, 0), self.count_io(root), f"fresh rerun, {count} records")
                self.assertEqual(("built", count, 0), self.count_io(root, force=True), f"forced rerun, {count} records")
        self.assertEqual([10, 10], fsyncs)  # independent of the record count

    @unittest.skipUnless(
        os.environ.get("HARNESS_SCALE_TESTS") == "1",
        "wall-clock scale test is opt-in: set HARNESS_SCALE_TESTS=1 to run it",
    )
    def test_generation_wall_clock_for_two_thousand_records(self) -> None:
        self.populate(self.root, 2000)
        started = time.monotonic()
        self.assertEqual("built", self.build()[0])
        self.assertLess(time.monotonic() - started, 60)
        started = time.monotonic()
        self.assertEqual("fresh", self.build()[0])
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(7, len(list((self.memory / "index").glob("*.md"))))


if __name__ == "__main__":
    unittest.main()
