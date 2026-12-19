"""Unit and process tests for the Antigravity memory_context Hook."""

from concurrent.futures import ThreadPoolExecutor
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / ".agents/hooks/memory_context.py"
HOOKS_JSON = ROOT / ".agents/hooks.json"

spec = importlib.util.spec_from_file_location("antigravity_memory_context", SCRIPT)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

ID_LINE = "- 実際のセッションID："
_REAL_REPLACE = os.replace


def _replace_with_retry(src, dst, attempts=10, delay=0.05):
    """Retry transient PermissionError (WinError 5) on Windows when EDR touches replaced state files."""
    for attempt in range(attempts):
        try:
            return _REAL_REPLACE(src, dst)
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(delay)


class _BytesStdin:
    """Minimal stdin stand-in providing .buffer.read() for memory_context.main()."""

    def __init__(self, data: bytes) -> None:
        self.buffer = io.BytesIO(data)


def decoded_size(out: str) -> int:
    """Length of the output as unescaped JSON; the cap counts decoded text, not backslash-u escapes."""
    return len(json.dumps(json.loads(out), ensure_ascii=False))


def record(title: str, state: str = "有効", skills: str = "[]", summary: str = "") -> str:
    return (
        "---\n"
        "schema_version: 2\n"
        "id: m-00000000-0000-4000-8000-000000000000\n"
        "created_at: 2026-12-12\n"
        f"related_skills: {skills}\n"
        f"title: {title}\n"
        f"summary: {summary}\n"
        "---\n\n"
        f"# {title}\n\n"
        f"- 状態：{state}\n"
    )


def sname(label: str, date: str = "2026-12-01") -> str:
    return f"{date}-s-{uuid.uuid5(uuid.NAMESPACE_DNS, label)}"


def num_name(i: int) -> str:
    return f"2026-12-01-s-{i:08x}-0000-4000-8000-000000000000"


def ag_rows(tool_calls=(), generic=(), user_input: bool = True, user_source: str = "USER_EXPLICIT"):
    rows = []
    if user_input:
        rows.append({"source": user_source, "type": "USER_INPUT", "content": "do it"})
    if tool_calls:
        rows.append({
            "type": "PLANNER_RESPONSE",
            "tool_calls": [{"name": name} for name in tool_calls],
        })
    for item in generic:
        rows.append({"type": "GENERIC", **item})
    return rows


class IsolatedHookTestCase(unittest.TestCase):
    """Redirect ROOT, INDEX and STATE to a resolved temporary directory so repo state is never touched."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.memory = self.root / ".harness/state/memory"
        self.sessions = self.memory / "sessions"
        self.index = self.memory / "index.md"
        self.state = self.root / ".harness/state/memory/context"
        for name, value in (("ROOT", self.root), ("INDEX", self.index), ("STATE", self.state)):
            p = patch.object(m, name, value)
            p.start()
            self.addCleanup(p.stop)
        p_replace = patch.object(os, "replace", _replace_with_retry)
        p_replace.start()
        self.addCleanup(p_replace.stop)

    def call_raw(self, raw_bytes: bytes) -> str:
        out = io.StringIO()
        with patch("sys.stdin", _BytesStdin(raw_bytes)), patch("sys.stdout", out):
            m.main()
        return out.getvalue()

    def call(self, event: str, conversation_id="conv-1", **extra) -> str:
        payload = {"hookEventName": event, **extra}
        if conversation_id is not None:
            payload["conversationId"] = conversation_id
        return self.call_raw(json.dumps(payload).encode("utf-8"))

    def write_summary(self, name: str, text: str) -> Path:
        directory = self.sessions / name
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "summary.md"
        path.write_text(text, encoding="utf-8")
        return path

    def assert_strict_inject_steps(self, out: str) -> str:
        self.assertTrue(out.isascii(), "output must be ASCII (ensure_ascii=True)")
        data = json.loads(out)
        self.assertEqual(set(data), {"injectSteps"})
        steps = data["injectSteps"]
        self.assertIsInstance(steps, list)
        self.assertEqual(len(steps), 1)
        self.assertEqual(set(steps[0]), {"systemMessage"})
        inner = steps[0]["systemMessage"]
        self.assertEqual(set(inner), {"systemMessage"})
        self.assertIsInstance(inner["systemMessage"], str)
        return inner["systemMessage"]

    def assert_strict_stop_continue(self, out: str) -> str:
        self.assertTrue(out.isascii(), "output must be ASCII (ensure_ascii=True)")
        data = json.loads(out)
        self.assertEqual(set(data), {"decision", "reason"})
        self.assertEqual(data["decision"], "continue")
        self.assertIsInstance(data["reason"], str)
        return data["reason"]


class SessionStartTests(IsolatedHookTestCase):
    def put_record(self, rel: str, text: str) -> Path:
        path = self.memory / "long-term" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def start_context(self, conversation_id="conv-1") -> str:
        out = self.call("SessionStart", conversation_id=conversation_id)
        if not out:
            return ""
        return self.assert_strict_inject_steps(out)

    def test_start_builds_index_and_emits_strict_inject_steps(self):
        self.assertEqual(self.call("SessionStart"), "")
        self.assertFalse(self.memory.exists())

        self.put_record("a.md", record("題名A", skills="[delegate-review]"))
        context = self.start_context()
        self.assertIn("[題名A](long-term/a.md)", context)
        self.assertTrue(self.index.is_file())
        self.assertTrue((self.memory / "index/delegate-review.md").is_file())

        self.put_record("b.md", record("題名B"))
        self.assertNotIn("題名B", self.index.read_text(encoding="utf-8"))
        updated = self.start_context()
        self.assertIn("[題名B](long-term/b.md)", updated)

    def test_overflow_limit_and_prefix_budget_boundary(self):
        self.memory.mkdir(parents=True)
        for i in range(101):
            self.write_summary(num_name(i), "- 記録状態：作業中\n")

        class Stub:
            memory_ensure = staticmethod(lambda root: "fresh")
            memory_overflow_text = staticmethod(lambda index, budget: "OVERFLOW_MARKER")

        budget = m.prefix_budget()
        for size, expect_whole in ((budget - 1, True), (budget, False)):
            self.index.write_text("x" * size, encoding="utf-8")
            with patch.object(m, "load_harness", return_value=Stub):
                out = self.call("SessionStart")
            context = self.assert_strict_inject_steps(out)
            self.assertEqual("x" * size in context, expect_whole, size)
            self.assertEqual("OVERFLOW_MARKER" in context, not expect_whole, size)
            self.assertLessEqual(decoded_size(out), m.OUTPUT_LIMIT)

    def test_overflow_injects_skill_table_never_partial_index(self):
        for i in range(100):
            skill = "[delegate-implement]" if i % 2 else "[yeet]"
            self.put_record(f"s{i:02d}.md", record(f"Skill付き題名{i:02d}", skills=skill, summary="あ" * 50))
        for i in range(10):
            self.put_record(f"f{i:02d}.md", record(f"関連なし題名{i:02d}"))

        out = self.call("SessionStart")
        context = self.assert_strict_inject_steps(out)
        self.assertNotIn("Skill付き題名", context)
        self.assertIn("- delegate-implement（50件）: .harness/state/memory/index/delegate-implement.md", context)
        self.assertIn("- yeet（50件）: .harness/state/memory/index/yeet.md", context)
        self.assertIn("作業で使う Skill のファイルを読んでください", context)
        self.assertEqual(context.count("](long-term/f"), 10)
        self.assertLessEqual(decoded_size(out), m.OUTPUT_LIMIT)

        # Even an unstructured huge index never emits a partial slice.
        class StubBuild:
            memory_ensure = staticmethod(lambda root: "fresh")
            memory_overflow_text = staticmethod(m.load_harness().memory_overflow_text)

        for raw_index, marker in (("\n".join(f"entry-{i:04d}" for i in range(2000)), "entry-"), ("z" * 20000, "zzzz")):
            self.index.write_text(raw_index, encoding="utf-8")
            with patch.object(m, "load_harness", return_value=StubBuild):
                out2 = self.call("SessionStart")
            context2 = self.assert_strict_inject_steps(out2)
            self.assertIn("作業で使う Skill のファイルを読んでください", context2)
            self.assertNotIn(marker, context2)
            self.assertLessEqual(decoded_size(out2), m.OUTPUT_LIMIT)

    def test_build_failure_falls_back_to_stale_index_or_long_term_listing(self):
        self.put_record("a.md", record("古い題名"))
        self.assertIn("古い題名", self.start_context())

        self.put_record("b.md", record("新しい題名"))
        with patch("os.replace", side_effect=PermissionError("locked")):
            stale_ctx = self.start_context()
        self.assertIn("古い題名", stale_ctx)
        self.assertNotIn("新しい題名", stale_ctx)
        self.assertIn(m.STALE_NOTE.strip(), stale_ctx)

        # Missing index.md with build failure triggers memory_fallback + BUILD_GUIDE.
        for name in ("index.md", "MEMORY.md", ".build-state.json"):
            (self.memory / name).unlink(missing_ok=True)
        self.put_record("v.md", record("見直し必要の記録", state="見直し必要"))
        self.put_record("r.md", record("反映済みの記録", state="反映済み。確認・更新日：2026-12-12") + "- 反映先：[x](../../../x.md)\n")
        self.put_record("x.md", record("失効の記録", state="失効"))
        with patch("os.replace", side_effect=PermissionError("locked")):
            fb_ctx = self.start_context()
        self.assertIn("[古い題名](long-term/a.md)", fb_ctx)
        self.assertIn("[見直し必要の記録](long-term/v.md)", fb_ctx)
        self.assertNotIn("反映済みの記録", fb_ctx)
        self.assertNotIn("失効の記録", fb_ctx)
        self.assertIn("harness.py memory build", fb_ctx)
        self.assertIn("PermissionError", fb_ctx)
        self.assertFalse(self.index.exists())

        # Unreadable HARNESS falls back to BUILD_GUIDE only when index.md is missing.
        with patch.object(m, "HARNESS", self.root / "missing.py"):
            guide_only = self.start_context()
        self.assertIn("harness.py memory build", guide_only)
        self.assertNotIn("古い題名", guide_only)

    def test_pending_summary_extracts_own_session_only(self):
        self.memory.mkdir(parents=True)
        self.index.write_text("entry\n", encoding="utf-8")
        own_name = sname("own")
        other_name = sname("other")
        prefix_match_name = sname("prefix")
        done_name = sname("done")

        self.write_summary(own_name, f"- 記録状態：作業中\n{ID_LINE}conv-1\n")
        self.write_summary(other_name, f"- 記録状態：作業中\n{ID_LINE}conv-2\n")
        self.write_summary(prefix_match_name, f"- 記録状態：作業中\n{ID_LINE}conv-10\n")
        self.write_summary(done_name, f"- 記録状態：今回分の整理済み\n{ID_LINE}conv-1\n")

        ctx = self.start_context(conversation_id="conv-1")
        self.assertIn(f"このセッションの記録: {own_name}", ctx)
        self.assertIn("「再開と作業中の記録の復旧」", ctx)
        self.assertNotIn(other_name, ctx)
        self.assertNotIn(prefix_match_name, ctx)
        self.assertNotIn(done_name, ctx)
        self.assertNotIn("他のセッションの記録", ctx)

        for empty_sid in (None, ""):
            empty_ctx = self.start_context(conversation_id=empty_sid)
            self.assertNotIn("このセッションの記録", empty_ctx)
            self.assertNotIn(own_name, empty_ctx)

        # More than 10 own records are capped at 10 + ' 他'.
        many = [sname(f"many-{i}") for i in range(12)]
        for name in many:
            self.write_summary(name, f"- 記録状態：作業中\n{ID_LINE}conv-many\n")
        many_ctx = self.start_context(conversation_id="conv-many")
        own_lines = [line for line in many_ctx.splitlines() if line.startswith("このセッションの記録: ")]
        self.assertEqual(len(own_lines), 1)
        self.assertEqual(own_lines[0].count("-s-"), 10)
        self.assertTrue(own_lines[0].endswith(" 他"))

    def test_scan_limit_is_1000(self):
        self.assertEqual(m.SCAN_LIMIT, 1000)


class PreInvocationTests(IsolatedHookTestCase):
    def test_invocation_zero_emits_once_and_nonzero_skips(self):
        self.memory.mkdir(parents=True)
        self.index.write_text("line\n" * 100, encoding="utf-8")

        # Non-zero or invalid invocationNum returns immediately without touching STATE.
        for bad_inv in (1, 2, -1, True, False, "0", None):
            with self.subTest(invocationNum=bad_inv):
                self.assertEqual(self.call("PreInvocation", invocationNum=bad_inv), "")
                self.assertFalse(self.state.exists())

        # First invocationNum == 0 emits NOTICE and writes state file.
        out = self.call("PreInvocation", conversation_id="conv-a", invocationNum=0)
        msg = self.assert_strict_inject_steps(out)
        self.assertEqual(msg, m.NOTICE)
        key = m.state_key({"conversationId": "conv-a"})
        state_file = self.state / m.ENVIRONMENT / f"{key}.json"
        self.assertTrue(state_file.is_file())
        self.assertEqual(json.loads(state_file.read_text(encoding="utf-8")), {"instruction_sent": True})

        # Second invocationNum == 0 for the same conversation emits nothing.
        self.assertEqual(self.call("PreInvocation", conversation_id="conv-a", invocationNum=0), "")
        # Different conversation emits once.
        out_b = self.call("PreInvocation", conversation_id="conv-b")  # omitted defaults to 0
        self.assertEqual(self.assert_strict_inject_steps(out_b), m.NOTICE)

    def test_under_100_lines_and_missing_id_emit_nothing(self):
        self.memory.mkdir(parents=True)
        self.index.write_text("line\n" * 99, encoding="utf-8")
        self.assertEqual(self.call("PreInvocation", invocationNum=0), "")
        self.assertFalse(self.state.exists())

        # Unicode line separators alone do not count as LF lines.
        self.index.write_text("x\u2028" * 150, encoding="utf-8")
        self.assertEqual(self.call("PreInvocation", invocationNum=0), "")
        self.assertFalse(self.state.exists())

        # 100 lines without trailing LF meets the threshold.
        self.index.write_text("line\n" * 99 + "last", encoding="utf-8")
        self.assertEqual(self.call("PreInvocation", conversation_id="", invocationNum=0), "")
        self.assertEqual(self.call("PreInvocation", conversation_id=None, invocationNum=0), "")
        out = self.call("PreInvocation", conversation_id="no-eol", invocationNum=0)
        self.assertEqual(self.assert_strict_inject_steps(out), m.NOTICE)

    def test_state_written_before_output_and_write_failure_emits_nothing(self):
        self.memory.mkdir(parents=True)
        self.index.write_text("line\n" * 100, encoding="utf-8")

        seen_counts = []

        class InspectingOut(io.StringIO):
            def write(self_, text: str) -> int:
                seen_counts.append(len(list((self.state / m.ENVIRONMENT).glob("*.json"))))
                return super().write(text)

        payload = json.dumps({"hookEventName": "PreInvocation", "conversationId": "order", "invocationNum": 0}).encode("utf-8")
        with patch("sys.stdin", _BytesStdin(payload)), patch("sys.stdout", InspectingOut()):
            m.main()
        self.assertTrue(seen_counts and all(c == 1 for c in seen_counts), seen_counts)

        # State write failure emits nothing.
        out = io.StringIO()
        fail_payload = json.dumps({"hookEventName": "PreInvocation", "conversationId": "fail", "invocationNum": 0}).encode("utf-8")
        with patch("sys.stdin", _BytesStdin(fail_payload)), patch("sys.stdout", out), patch.object(m.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                m.main()
        self.assertEqual(out.getvalue(), "")

    def test_lock_file_exclusion_and_parallel_invocation(self):
        self.memory.mkdir(parents=True)
        self.index.write_text("line\n" * 100, encoding="utf-8")
        self.state.mkdir(parents=True, exist_ok=True)
        lock = self.state / "antigravity.lock"
        with m.lock_file(lock):
            pass

        probe = (
            "import importlib.util, pathlib, sys\n"
            "spec = importlib.util.spec_from_file_location('m', sys.argv[1])\n"
            "mod = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(mod)\n"
            "with mod.lock_file(pathlib.Path(sys.argv[2])):\n"
            "    print('locked')\n"
        )
        res = subprocess.run([sys.executable, "-X", "utf8", "-c", probe, str(SCRIPT), str(lock)], capture_output=True, text=True, timeout=20)
        self.assertEqual(res.stdout.strip(), "locked", res.stderr)

        parallel_code = (
            "import importlib.util, io, json, pathlib, sys\n"
            "spec = importlib.util.spec_from_file_location('m', sys.argv[1])\n"
            "mod = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(mod)\n"
            "mod.ROOT = pathlib.Path(sys.argv[2])\n"
            "mod.INDEX = pathlib.Path(sys.argv[3])\n"
            "mod.STATE = pathlib.Path(sys.argv[4])\n"
            "data = json.dumps({'hookEventName': 'PreInvocation', 'conversationId': 'parallel', 'invocationNum': 0}).encode('utf-8')\n"
            "class S: buffer = io.BytesIO(data)\n"
            "sys.stdin = S()\n"
            "mod.main()\n"
        )

        def run_one(_: int) -> str:
            r = subprocess.run(
                [sys.executable, "-X", "utf8", "-c", parallel_code, str(SCRIPT), str(self.root), str(self.index), str(self.state)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            return r.stdout

        with ThreadPoolExecutor(max_workers=8) as pool:
            outputs = list(pool.map(run_one, range(8)))
        self.assertEqual(sum(bool(s.strip()) for s in outputs), 1)


class StopTests(IsolatedHookTestCase):
    CONFIG = ".agents/skills/repository-memory/references/stop-nudge.json"

    def setUp(self) -> None:
        super().setUp()
        self.sessions.mkdir(parents=True, exist_ok=True)

    def stop_call(self, conversation_id="conv-1", termination="NO_TOOL_CALL", continuation=False, **extra) -> str:
        payload = {
            "hookEventName": "Stop",
            "terminationReason": termination,
            "continuationActive": continuation,
            **extra,
        }
        if conversation_id is not None:
            payload["conversationId"] = conversation_id
        return self.call_raw(json.dumps(payload).encode("utf-8"))

    def nudged(self, out: str) -> bool:
        if not out.strip():
            return False
        self.assert_strict_stop_continue(out)
        return True

    def run_turns(self, count: int, **kw) -> list[bool]:
        return [self.nudged(self.stop_call(**kw)) for _ in range(count)]

    def write_transcript(self, rows, name: str = "transcript.jsonl") -> str:
        path = self.root / name
        path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        return str(path)

    def write_config(self, data, raw: bool = False) -> Path:
        path = self.root / self.CONFIG
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data if raw else json.dumps(data), encoding="utf-8")
        return path

    def test_nudge_on_nth_turn_and_guards(self):
        # continuationActive: true and non-NO_TOOL_CALL terminationReason neither nudge nor create state.
        self.assertEqual(self.stop_call(continuation=True), "")
        for reason in ("ERROR", "USER_CANCELED", "MAX_INVOCATIONS", None):
            self.assertEqual(self.stop_call(termination=reason), "")
        self.assertEqual(self.stop_call(conversation_id=""), "")
        self.assertEqual(self.stop_call(conversation_id=None), "")
        self.assertFalse(self.state.exists())

        # N=10 default: fires on turns 10, 20, 30 and stops at K=3.
        outputs = [self.stop_call(conversation_id="fmt") for _ in range(40)]
        fired = [i + 1 for i, o in enumerate(outputs) if o.strip()]
        self.assertEqual(fired, [10, 20, 30])
        reason = self.assert_strict_stop_continue(outputs[9])
        self.assertIn(f"{ID_LINE}fmt", reason)
        self.assertIn("repository-memory Skill", reason)

    def test_work_signal_summary_reset_and_state_write_first(self):
        # Edit tool triggers on turn 1, then M=3 -> turns 1, 4, 7 (up to K=3).
        edit_transcript = self.write_transcript(ag_rows(tool_calls=["edit_file"]), "edit.jsonl")
        results = self.run_turns(10, conversation_id="work-m", transcriptPath=edit_transcript)
        self.assertEqual([i + 1 for i, r in enumerate(results) if r], [1, 4, 7])

        # Updating summary.md resets prompts=0 and restarts the interval.
        summary = self.write_summary(sname("reset"), f"{ID_LINE}reset-sid\n- 記録状態：作業中\n秘密情報\n")
        self.assertEqual(self.run_turns(10, conversation_id="reset-sid"), [False] * 10)  # turn 1 restarted interval
        self.assertEqual([i + 11 for i, r in enumerate(self.run_turns(25, conversation_id="reset-sid")) if r], [11, 21, 31])
        old_mtime = summary.stat().st_mtime_ns
        os.utime(summary, ns=(old_mtime + 5_000_000_000, old_mtime + 5_000_000_000))
        self.assertEqual([i + 1 for i, r in enumerate(self.run_turns(15, conversation_id="reset-sid")) if r], [11])

        # State JSON contains only counter keys (never secret summary text), and memory files stay untouched.
        before_memory = sorted(str(p) for p in self.memory.rglob("*"))
        self.assertEqual([p for p in self.memory.rglob("*.json") if self.state not in p.parents], [])
        state_file = self.state / m.ENVIRONMENT / f"{m.state_key({'conversationId': 'reset-sid'})}-stop.json"
        saved = state_file.read_text(encoding="utf-8")
        self.assertEqual(set(json.loads(saved)), {"turns", "last_prompt_turn", "prompts", "summary_mtime"})
        self.assertNotIn("秘密", saved)
        self.assertEqual(sorted(str(p) for p in self.memory.rglob("*")), before_memory)

        # State write failure never emits decision: "continue".
        self.run_turns(9, conversation_id="fail-stop")
        out = io.StringIO()
        payload = json.dumps({
            "hookEventName": "Stop",
            "conversationId": "fail-stop",
            "terminationReason": "NO_TOOL_CALL",
            "continuationActive": False,
        }).encode("utf-8")
        with patch("sys.stdin", _BytesStdin(payload)), patch("sys.stdout", out), patch.object(m.os, "replace", side_effect=OSError("fail")):
            with self.assertRaises(OSError):
                m.main()
        self.assertEqual(out.getvalue(), "")

    def test_work_signal_variants_and_fallbacks(self):
        # All EDIT_TOOLS and SUBAGENT_TOOLS trigger on turn 1.
        for tool in sorted(m.EDIT_TOOLS | m.SUBAGENT_TOOLS):
            with self.subTest(tool=tool):
                path = self.write_transcript(ag_rows(tool_calls=[tool]), f"{tool}.jsonl")
                self.assertTrue(self.nudged(self.stop_call(conversation_id=f"t-{tool}", transcriptPath=path)))

        # Tool call threshold T=5: 4 calls does not trigger, 5 calls triggers.
        four = self.write_transcript(ag_rows(tool_calls=["read_file"] * 4), "four.jsonl")
        five = self.write_transcript(ag_rows(tool_calls=["read_file"] * 5), "five.jsonl")
        self.assertFalse(self.nudged(self.stop_call(conversation_id="four", transcriptPath=four)))
        self.assertTrue(self.nudged(self.stop_call(conversation_id="five", transcriptPath=five)))

        # GENERIC errors: status == ERROR, truthy error, Command exited with code != 0.
        for idx, gen in enumerate((
            {"status": "ERROR"},
            {"error": "boom"},
            {"content": "output\nCommand exited with code 1\n"},
            {"content": "Command exited with code 127"},
        )):
            with self.subTest(err_case=idx):
                path = self.write_transcript(ag_rows(generic=[gen]), f"err-{idx}.jsonl")
                self.assertTrue(self.nudged(self.stop_call(conversation_id=f"err-{idx}", transcriptPath=path)))

        # Command exited with code 0 and benign GENERIC do not trigger.
        ok_path = self.write_transcript(
            ag_rows(tool_calls=["read_file"], generic=[{"status": "DONE", "error": "", "content": "Command exited with code 0\nok"}]),
            "ok.jsonl",
        )
        self.assertEqual(self.run_turns(9, conversation_id="ok", transcriptPath=ok_path), [False] * 9)

        # Previous turn signs are ignored once a newer USER_EXPLICIT + USER_INPUT starts.
        prior_turn = ag_rows(tool_calls=["edit_file"], generic=[{"status": "ERROR"}])
        current_turn = ag_rows(tool_calls=["read_file"])
        implicit_only = ag_rows(tool_calls=["read_file"], user_source="USER_IMPLICIT")
        mixed_path = self.write_transcript(prior_turn + current_turn, "mixed.jsonl")
        self.assertFalse(self.nudged(self.stop_call(conversation_id="mixed", transcriptPath=mixed_path)))
        implicit_path = self.write_transcript(prior_turn + implicit_only, "implicit.jsonl")
        self.assertTrue(self.nudged(self.stop_call(conversation_id="implicit", transcriptPath=implicit_path)))

        # Tail window (> 512 KiB) still detects current turn at the end.
        pad = [{"type": "GENERIC", "content": "x" * 1024}] * 600
        tail_path = self.write_transcript(ag_rows(tool_calls=["read_file"]) + pad + ag_rows(tool_calls=["write_file"], user_input=False), "tail.jsonl")
        self.assertTrue(self.nudged(self.stop_call(conversation_id="tail", transcriptPath=tail_path)))

        # Broken or missing transcriptPath falls back to False without blocking turn counting.
        bad = self.root / "bad.jsonl"
        bad.write_bytes(b"\xff\xfe not json\n{\"type\": 1}\n[1]\n")
        for idx, tp in enumerate((str(self.root / "missing.jsonl"), str(bad), 123, "")):
            with self.subTest(tp=tp):
                res = self.run_turns(10, conversation_id=f"bad-{idx}", transcriptPath=tp)
                self.assertEqual(res, [False] * 9 + [True])

    def test_stop_nudge_config_and_per_key_fallback(self):
        # Missing config uses defaults (N=10).
        self.assertEqual([i + 1 for i, r in enumerate(self.run_turns(10, conversation_id="cfg-miss")) if r], [10])

        # Custom valid config (with UTF-8 BOM) applies N, M, K, T.
        cfg = self.write_config("", raw=True)
        cfg.write_bytes(b"\xef\xbb\xbf" + json.dumps({
            "interval_turns": 2,
            "max_prompts_without_update": 2,
        }).encode("utf-8"))
        self.assertEqual([i + 1 for i, r in enumerate(self.run_turns(8, conversation_id="cfg-n")) if r], [2, 4])

        self.write_config({
            "interval_turns": 10,
            "work_interval_turns": 4,
            "max_prompts_without_update": 2,
            "work_tool_calls": 2,
        })
        two_calls = self.write_transcript(ag_rows(tool_calls=["read_file", "grep_search"]), "two.jsonl")
        self.assertEqual([i + 1 for i, r in enumerate(self.run_turns(6, conversation_id="cfg-m", transcriptPath=two_calls)) if r], [1, 5])
        self.write_config({"work_tool_calls": 4})
        self.assertEqual(self.run_turns(4, conversation_id="cfg-t4", transcriptPath=two_calls), [False] * 4)

        # Invalid values fall back per key while preserving valid sibling keys.
        for bad in (0, -1, 1.5, "2", True, False, None, [2], {}):
            with self.subTest(bad=bad):
                self.write_config({"interval_turns": bad, "max_prompts_without_update": 1})
                self.assertEqual([i + 1 for i, r in enumerate(self.run_turns(12, conversation_id=f"bad-{bad!r}")) if r], [10])

        self.write_config({"interval_turns": True, "work_interval_turns": "x", "max_prompts_without_update": 2, "work_tool_calls": 0})
        self.assertEqual([i + 1 for i, r in enumerate(self.run_turns(25, conversation_id="sib")) if r], [10, 20])

        # Broken JSON / non-dict JSON / non-UTF8 bytes / unreadable directory fall back to defaults.
        for name, raw in (("empty", ""), ("broken", '{"interval_turns": 2'), ("list", "[2]"), ("str", '"x"')):
            with self.subTest(name=name):
                self.write_config(raw, raw=True)
                self.assertEqual([i + 1 for i, r in enumerate(self.run_turns(10, conversation_id=f"raw-{name}")) if r], [10])

        cfg.write_bytes(b"\xff\xfe\x00")
        self.assertEqual([i + 1 for i, r in enumerate(self.run_turns(10, conversation_id="bin")) if r], [10])
        cfg.unlink()
        cfg.mkdir()
        self.assertEqual([i + 1 for i, r in enumerate(self.run_turns(10, conversation_id="dir")) if r], [10])


class ProcessTests(unittest.TestCase):
    def _make_isolated_repo(self, temp: str) -> tuple[Path, Path]:
        temp_root = Path(temp).resolve()
        repo = temp_root / "repo with space"
        agents_dir = repo / ".agents"
        hooks_dir = agents_dir / "hooks"
        hooks_dir.mkdir(parents=True)
        (repo / ".harness/scripts").mkdir(parents=True)
        (repo / ".agents/skills/repository-memory/references").mkdir(parents=True)
        (repo / ".harness/state/memory/long-term/2026/12").mkdir(parents=True)

        shutil.copy2(ROOT / "pyproject.toml", repo / "pyproject.toml")
        shutil.copy2(ROOT / "uv.lock", repo / "uv.lock")
        shutil.copy2(SCRIPT, hooks_dir / "memory_context.py")
        shutil.copy2(ROOT / ".harness/scripts/harness.py", repo / ".harness/scripts/harness.py")
        shutil.copy2(
            ROOT / ".agents/skills/repository-memory/references/stop-nudge.json",
            repo / ".agents/skills/repository-memory/references/stop-nudge.json",
        )
        (repo / ".harness/state/memory/long-term/2026/12/m-00000000-0000-4000-8000-000000000000.md").write_text(
            record("テスト用長期記録", skills="[delegate-implement]"),
            encoding="utf-8",
        )
        return repo, agents_dir

    def test_bom_unknown_and_broken_inputs_fail_open(self):
        with tempfile.TemporaryDirectory() as temp:
            repo, _ = self._make_isolated_repo(temp)
            isolated_script = repo / ".agents/hooks/memory_context.py"

            for payload in (
                b"",
                b"not json",
                b"[]",
                b"null",
                b'"text"',
                b"\xff\xfe",
                json.dumps({"hookEventName": "Unknown", "conversationId": "c"}).encode("utf-8"),
                json.dumps({"hookEventName": "SessionEnd", "conversationId": "c"}).encode("utf-8"),
                b"\xef\xbb\xbf" + json.dumps({"hookEventName": "PreInvocation", "conversationId": "c", "invocationNum": 1}).encode("utf-8"),
            ):
                with self.subTest(payload=payload):
                    res = subprocess.run(
                        [sys.executable, "-X", "utf8", str(isolated_script)],
                        input=payload,
                        capture_output=True,
                        timeout=20,
                    )
                    self.assertEqual((res.returncode, res.stdout), (0, b""), res.stderr.decode("utf-8", errors="replace"))

            # BOM UTF-8 with valid SessionStart succeeds and writes only inside the isolated repo.
            bom_start = b"\xef\xbb\xbf" + json.dumps({"hookEventName": "SessionStart", "conversationId": "bom-テスト"}).encode("utf-8")
            res = subprocess.run(
                [sys.executable, "-X", "utf8", str(isolated_script)],
                input=bom_start,
                capture_output=True,
                timeout=30,
            )
            self.assertEqual(res.returncode, 0, res.stderr.decode("utf-8", errors="replace"))
            data = json.loads(res.stdout.decode("ascii"))
            self.assertEqual(set(data), {"injectSteps"})
            self.assertIn("テスト用長期記録", data["injectSteps"][0]["systemMessage"]["systemMessage"])

    def test_configured_hook_commands_in_isolated_spaced_repo(self):
        if not shutil.which("uv"):
            self.skipTest("uv is required")
        shell_prefix = ["cmd", "/c"] if os.name == "nt" else ["sh", "-c"]
        if not shutil.which(shell_prefix[0]):
            self.skipTest(f"{shell_prefix[0]} is required")

        mc_hooks = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))["memory-context"]
        with tempfile.TemporaryDirectory() as temp:
            repo, agents_dir = self._make_isolated_repo(temp)
            env = {k: v for k, v in os.environ.items() if k not in ("VIRTUAL_ENV", "UV_CACHE_DIR")}
            env["PYTHONUTF8"] = "1"

            # The hook runs with the Python that `uv run --no-sync --offline` picks in this repo, which has no
            # dependencies installed. Python < 3.11 then lacks both tomllib and tomli, so harness.py cannot import:
            # skip instead of failing for that environment. Any other probe result goes on to the real assertions.
            (repo / "probe.py").write_text(
                "import importlib.util, sys\n"
                "sys.exit(0 if importlib.util.find_spec('tomllib') or importlib.util.find_spec('tomli') else 3)\n",
                encoding="utf-8",
            )
            uv_prefix = mc_hooks["SessionStart"][0]["command"].rsplit(" python ", 1)[0]
            probe = subprocess.run(
                shell_prefix + [f"{uv_prefix} python -X utf8 ../probe.py"],
                cwd=agents_dir,
                capture_output=True,
                env=env,
            )
            if probe.returncode == 3:
                self.skipTest("the Python chosen by `uv run --no-sync` has neither tomllib nor tomli (needs Python 3.11+)")

            # 1. SessionStart via hooks.json command
            start_hook = mc_hooks["SessionStart"][0]
            start_payload = json.dumps({"hookEventName": "SessionStart", "conversationId": "proc-start"}).encode("utf-8")
            t0 = time.monotonic()
            start_res = subprocess.run(
                shell_prefix + [start_hook["command"]],
                cwd=agents_dir,
                input=start_payload,
                capture_output=True,
                env=env,
            )
            elapsed = time.monotonic() - t0
            self.assertEqual(start_res.returncode, 0, start_res.stderr.decode("utf-8", errors="replace"))
            self.assertLess(elapsed, start_hook["timeout"])
            start_out = json.loads(start_res.stdout.decode("ascii"))
            self.assertEqual(set(start_out), {"injectSteps"})
            self.assertEqual(set(start_out["injectSteps"][0]), {"systemMessage"})
            self.assertEqual(set(start_out["injectSteps"][0]["systemMessage"]), {"systemMessage"})
            self.assertIn("テスト用長期記録", start_out["injectSteps"][0]["systemMessage"]["systemMessage"])
            self.assertTrue((repo / ".harness/state/memory/index.md").is_file())
            self.assertFalse((agents_dir / "uv.cache").exists())

            # 2. Stop via hooks.json command (with work sign transcript -> immediate continue)
            transcript = repo / "transcript.jsonl"
            transcript.write_text(
                "\n".join(json.dumps(r) for r in ag_rows(tool_calls=["edit_file"])) + "\n",
                encoding="utf-8",
            )
            stop_hook = mc_hooks["Stop"][0]
            stop_payload = json.dumps({
                "hookEventName": "Stop",
                "conversationId": "proc-stop",
                "terminationReason": "NO_TOOL_CALL",
                "continuationActive": False,
                "transcriptPath": str(transcript),
            }).encode("utf-8")
            t1 = time.monotonic()
            stop_res = subprocess.run(
                shell_prefix + [stop_hook["command"]],
                cwd=agents_dir,
                input=stop_payload,
                capture_output=True,
                env=env,
            )
            elapsed_stop = time.monotonic() - t1
            self.assertEqual(stop_res.returncode, 0, stop_res.stderr.decode("utf-8", errors="replace"))
            self.assertLess(elapsed_stop, stop_hook["timeout"])
            stop_out = json.loads(stop_res.stdout.decode("ascii"))
            self.assertEqual(set(stop_out), {"decision", "reason"})
            self.assertEqual(stop_out["decision"], "continue")
            self.assertIn(f"{ID_LINE}proc-stop", stop_out["reason"])
            self.assertFalse((agents_dir / "uv.cache").exists())


if __name__ == "__main__":
    unittest.main()
