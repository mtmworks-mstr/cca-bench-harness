"""agent-dispatch ランナーのモック検査（D1〜D4）。

実 CLI は呼ばない。探索と保護をプロセス内で差し替える。
テストは実リポジトリの文書・設定の値に依存しない。
"""

from __future__ import annotations

import datetime as dt
import contextlib
import importlib.util
import inspect
import itertools
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / ".agents" / "skills" / "agent-dispatch" / "scripts" / "dispatch.py"
sys.path.insert(0, str(SCRIPT.parent))
from dispatch_core import common, discovery, guard, history, process, registry, service
from dispatch_core.adapters import antigravity, claude, codex, transcripts

spec = importlib.util.spec_from_file_location("agent_dispatch_runner", SCRIPT)
dispatch = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = dispatch
spec.loader.exec_module(dispatch)

CALLERS = ("codex", "claude")

REQUEST = (
    "## 期待するゴール\n- 結果を回答する ✓\n## 許可する作業\n- 読み取り\n"
    "## 実行してはいけない作業\n- 編集\n## 必要なコンテキスト\n- 日本語の文脈\n## 完了条件\n- 回答がある\n"
)


def stub_main(here, argv, data, cwd):
    """スタブ子の本体。場面（scenario.json）に従い、呼出しを記録して標準出力の bytes と終了コードを返す。"""
    scen = json.loads((Path(here) / "scenario.json").read_text(encoding="utf-8"))
    log = Path(here) / "calls.jsonl"
    starts = 0
    if log.exists():
        starts = sum(
            1
            for line in log.read_text(encoding="utf-8").splitlines()
            if json.loads(line)["event"] == "start"
        )
    call = scen["calls"][min(starts - scen.get("offset", 0), len(scen["calls"]) - 1)]
    entry = {
        "event": "start",
        "argv": argv,
        "stdin": data.decode("utf-8"),
        "cwd": cwd,
        "time": time.time(),
    }
    if call.get("probe"):
        found = []
        for dp, _, fs in os.walk(os.path.join(cwd, ".harness/state")):
            for name in fs:
                if name.endswith(".md"):
                    found.append(Path(dp, name).read_text(encoding="utf-8"))
        entry["probe"] = found
    for i, a in enumerate(argv):
        if a == "--output-last-message":
            entry["last_message_path"] = argv[i + 1]
        elif a == "--settings" and i + 1 < len(argv):
            entry["settings_path"] = argv[i + 1]
            try:
                entry["settings_content"] = json.loads(
                    Path(argv[i + 1]).read_text(encoding="utf-8")
                )
            except (OSError, ValueError):
                pass
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")
    fmt = lambda s: s.replace("{cwd}", cwd)
    time.sleep(call.get("sleep", 0))
    out = ""
    if "raw_stdout" in call:
        out = call["raw_stdout"]
    elif "claude" in call:
        obj = {k: v for k, v in call["claude"].items() if v != "__omit__"}
        if isinstance(obj.get("result"), str):
            obj["result"] = fmt(obj["result"])
        out = json.dumps(obj) + "\n"
    elif "codex" in call:
        c = call["codex"]
        events = []
        if c.get("thread_id"):
            events.append({"type": "thread.started", "thread_id": c["thread_id"]})
        events.append({"type": "turn.started"})
        events.extend(c.get("extra", []))
        if not c.get("omit_completed"):
            events.append({"type": "turn.completed"})
        out = "".join(json.dumps(e) + "\n" for e in events) + c.get("raw_tail", "")
        if c.get("message") is not None and entry.get("last_message_path"):
            Path(entry["last_message_path"]).write_bytes(
                fmt(c["message"]).encode("utf-8")
            )
    elif "antigravity" in call:
        a = call["antigravity"]
        events = []
        if not a.get("omit_init"):
            init_ev = {"event": "init"}
            if a.get("init_id") is not None:
                init_ev["conversation_id"] = a["init_id"]
            elif a.get("conversation_id") not in (None, "__omit__"):
                init_ev["conversation_id"] = a["conversation_id"]
            events.append(init_ev)
        events.extend(a.get("extra", []))
        if not a.get("omit_result"):
            res_body = dict(a.get("result_obj", {}))
            if "conversation_id" not in res_body and a.get("conversation_id") != "__omit__":
                res_body["conversation_id"] = a.get("conversation_id", "child-1")
            if "status" not in res_body and a.get("status") != "__omit__":
                res_body["status"] = a.get("status", "SUCCESS")
            if "response" not in res_body and a.get("response") != "__omit__":
                resp = a.get("response", "回答です。")
                res_body["response"] = fmt(resp) if isinstance(resp, str) else resp
            if a.get("error") is not None:
                res_body["error"] = a["error"]
            if a.get("usage") is not None:
                res_body["usage"] = a["usage"]
            events.append({"event": "result", "result": res_body})
        out = "".join(json.dumps(e) + "\n" for e in events) + a.get("raw_tail", "")
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"event": "end", "time": time.time()}) + "\n")
    return out.encode("utf-8"), call.get("exit", 0)


# 実行ファイルとして置くスタブは、上の関数をそのまま使う。
STUB = (
    "import json, os, sys, time\nfrom pathlib import Path\n\n"
    + inspect.getsource(stub_main)
    + """

if __name__ == "__main__":
    here = os.path.dirname(os.path.abspath(__file__))
    if sys.argv[1:] == ["--version"]:
        print(json.loads((Path(here) / "scenario.json").read_text(encoding="utf-8")).get("version", "stub 1.0.0"))
        sys.exit(0)
    out, code = stub_main(here, sys.argv[1:], sys.stdin.buffer.read(), os.getcwd())
    sys.stdout.buffer.write(out)
    sys.stdout.flush()
    sys.exit(code)
"""
)

_TEMPLATE = {}
_TEMPLATE_LOCK = threading.Lock()


def _cleanup_git_template() -> None:
    """遅延作成したテンプレート Git リポジトリがあれば解放する。"""
    with _TEMPLATE_LOCK:
        folder = _TEMPLATE.pop("folder", None)
        _TEMPLATE.pop("git", None)
    if folder is not None:
        folder.cleanup()


def _ensure_git_template() -> Path:
    """実 git を使うテスト用に、空のリポジトリの .git を必要なときだけ1回作る。"""
    with _TEMPLATE_LOCK:
        git_dir = _TEMPLATE.get("git")
        if git_dir is None:
            folder = tempfile.TemporaryDirectory()
            try:
                subprocess.run(["git", "init", "-q", folder.name], check=True)
            except Exception:
                folder.cleanup()
                raise
            git_dir = Path(folder.name) / ".git"
            _TEMPLATE["folder"] = folder
            _TEMPLATE["git"] = git_dir
            unittest.addModuleCleanup(_cleanup_git_template)
        return git_dir


def tearDownModule():
    """遅延作成したテンプレート Git リポジトリがあれば解放する。"""
    _cleanup_git_template()


class Direction:
    """親の種別に応じて、子の出力をスタブ用の場面として組み立てる。"""

    def __init__(self, caller: str, target: str | None = None):
        self.caller = caller
        self.target = target or common.TARGET_OF[caller]

    def _ok(self, sid, text, thread=True, **call):
        if self.target == "claude":
            body = {
                "session_id": sid,
                "is_error": False,
                "subtype": "success",
                "result": text,
            }
            return {"claude": body, **call}
        if self.target == "antigravity":
            body = {
                "conversation_id": sid,
                "status": "SUCCESS",
                "response": text,
            }
            return {"antigravity": body, **call}
        return {
            "codex": {"thread_id": sid if thread else None, "message": text},
            **call,
        }

    def preflight(
        self,
        sid="child-1",
        text=None,
        answer_id=None,
        cwd="{cwd}",
        log="未確認",
        **call,
    ):
        text = (
            text
            if text is not None
            else f"session_id: {answer_id or sid}\nlog_path: {log}\ncwd: {cwd}"
        )
        return self._ok(sid, text, **call)

    def reply(self, sid="child-1", text="回答です。", **call):
        return self._ok(sid, text, **call)

    def patch(self, scene, **changes):
        """claude なら本体の項目、codex/antigravity ならそれぞれの項目を変えた場面を返す。"""
        scene = json.loads(json.dumps(scene))
        key = self.target if self.target in ("claude", "antigravity") else "codex"
        for name, value in changes.items():
            scene[key][name] = value
        return scene

    def bad_outputs(self):
        """成功条件を満たさない出力の場面（名前, 場面）。プリフライトと再開の両方で使う。"""
        base = lambda: self.reply()
        cases = [("非ゼロ終了", {**base(), "exit": 1})]
        if self.target == "claude":
            cases += [
                ("JSON でない", {"raw_stdout": "not json"}),
                ("JSON が配列", {"raw_stdout": "[1]"}),
                ("is_error true", self.patch(base(), is_error=True)),
                ("is_error 欠損", self.patch(base(), is_error="__omit__")),
                ("subtype 異常", self.patch(base(), subtype="error_during_execution")),
                ("session_id 欠損", self.patch(base(), session_id="__omit__")),
                ("result が文字列でない", self.patch(base(), result=123)),
            ]
        elif self.target == "antigravity":
            cases += [
                ("NDJSON でない", {"raw_stdout": "not json\n"}),
                ("NDJSON が配列", {"raw_stdout": "[1]\n"}),
                ("result イベント欠損", self.patch(base(), omit_result=True)),
                (
                    "status 異常",
                    self.patch(base(), status="ERROR", error={"message": "失敗した"}),
                ),
                ("conversation_id 欠損", self.patch(base(), conversation_id="__omit__")),
                ("conversation_id 不正", self.patch(base(), conversation_id="bad/id")),
                ("response 空", self.patch(base(), response="   ")),
                ("response が文字列でない", self.patch(base(), response=123)),
            ]
        else:
            cases += [
                (
                    "JSONL 解析不能",
                    {
                        "codex": {
                            "thread_id": "child-1",
                            "message": "x",
                            "raw_tail": "oops\n",
                        }
                    },
                ),
                (
                    "turn.failed",
                    {
                        "codex": {
                            "thread_id": "child-1",
                            "message": "x",
                            "extra": [{"type": "turn.failed"}],
                        }
                    },
                ),
                (
                    "error",
                    {
                        "codex": {
                            "thread_id": "child-1",
                            "message": "x",
                            "extra": [{"type": "error"}],
                        }
                    },
                ),
                (
                    "completed 欠損",
                    {
                        "codex": {
                            "thread_id": "child-1",
                            "message": "x",
                            "omit_completed": True,
                        }
                    },
                ),
                (
                    "最終メッセージのファイルなし",
                    {"codex": {"thread_id": "child-1", "message": None}},
                ),
            ]
        return cases


class Env:
    """一時リポジトリとスタブ子。real=False なら、子の起動と git の呼出しをプロセス内の代替に差し替えて速くする。"""

    def __init__(
        self,
        test: unittest.TestCase,
        caller: str,
        real: bool = False,
        target: str | None = None,
    ):
        self.test = test
        self._stack = contextlib.ExitStack()
        test.addCleanup(self._stack.close)
        self.counter = itertools.count()
        self.target = target or common.TARGET_OF[caller]
        self._explicit_target = target
        self.dir = Direction(caller, target=self.target)
        self.caller = caller
        tmp = tempfile.TemporaryDirectory()
        self._stack.callback(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "repo"
        self.stubs = Path(tmp.name).resolve() / "stub"
        self.root.mkdir()
        self.stubs.mkdir()
        self.real = real
        if real:
            shutil.copytree(_ensure_git_template(), self.root / ".git")
        # 正本の探索の根は必ず一時フォルダへ向け、実ホームを探索させない（計画 §7）。
        self.home = Path(tmp.name).resolve() / "home"
        self.codex_home = Path(tmp.name).resolve() / "codex-home"
        self.claude_home = Path(tmp.name).resolve() / "claude-home"
        self.home.mkdir()
        self.tmp_root = Path(tmp.name).resolve()
        patcher = mock.patch.dict(
            os.environ,
            {
                "CODEX_HOME": str(self.codex_home),
                "CLAUDE_CONFIG_DIR": str(self.claude_home),
                "USERPROFILE": str(self.home),
                "HOME": str(self.home),
            },
        )
        patcher.start()
        self._stack.callback(patcher.stop)
        self.searched_roots: list[Path] = []
        adapter = registry.ADAPTERS[self.target]
        real_find = adapter.find_transcript

        def recording_find(root, child_id, real_find=real_find):
            self.searched_roots.append(Path(root))
            return real_find(root, child_id)

        patcher = mock.patch.object(adapter, "find_transcript", recording_find)
        patcher.start()
        self._stack.callback(patcher.stop)
        self._stack.callback(self._assert_only_temporary_roots)
        self.write_gitignore(True)
        self.base = self.root / ".harness/state" / "skills" / "agent-dispatch"
        (self.stubs / "stub.py").write_text(STUB, encoding="utf-8")
        if os.name == "nt":
            self.exe = self.stubs / "child.cmd"
            self.exe.write_text(
                f'@echo off\r\n"{sys.executable}" "{self.stubs / "stub.py"}" %*\r\n',
                encoding="utf-8",
            )
        else:
            self.exe = self.stubs / "child"
            self.exe.write_text(
                f'#!/bin/sh\nexec "{sys.executable}" "{self.stubs / "stub.py"}" "$@"\n',
                encoding="utf-8",
            )
            self.exe.chmod(0o755)
        self.scenario([])
        def discover(target, root):
            if not self.exe.exists():
                return [], []
            return [{"id": "fixture-id", "path": str(self.exe), "sha256": "a" * 64,
                     "sources": ["fixture"], "recommended": True, "running": None, "extensions": []}], []

        for obj, name, fake in ((discovery, "discover", discover),
                                (registry, "discover", discover),
                                (guard, "probe", lambda *args: "fixture 1.0"),
                                (guard, "protected", lambda *args: contextlib.nullcontext())):
            patcher = mock.patch.object(obj, name, fake)
            patcher.start()
            self._stack.callback(patcher.stop)
        if not real:
            self._fake_processes()

    def close(self) -> None:
        self._stack.close()

    def _assert_only_temporary_roots(self) -> None:
        for root in self.searched_roots:
            self.test.assertTrue(
                root.resolve().is_relative_to(self.tmp_root), "実ホームを探索した"
            )

    def transcript_file(self, child_id: str, name: str | None = None) -> Path:
        """子の正本の置き場所（依頼先の CLI の形式）。フォルダは作らない。"""
        if self.dir.target == "claude":
            return (
                self.claude_home / "projects" / (name or "proj-a") / f"{child_id}.jsonl"
            )
        if self.dir.target == "antigravity":
            return (
                self.home
                / ".gemini"
                / "antigravity-cli"
                / "brain"
                / child_id
                / ".system_generated"
                / "logs"
                / "transcript.jsonl"
            )
        stem = f"rollout-2026-12-02T10-00-00-{child_id}"
        return self.codex_home / "sessions" / (name or "2026/12/02") / f"{stem}.jsonl"

    def transcript_lines(self, child_id: str, count: int, tag: str = "v1") -> bytes:
        """依頼先の CLI の形式の JSONL（先頭に ID を持つレコード）。"""
        rows = []
        for index in range(count):
            if self.dir.target == "claude":
                rows.append({"sessionId": child_id, "n": index, "tag": tag})
            elif self.dir.target == "antigravity":
                if index == 0:
                    rows.append(
                        {
                            "type": "PLANNER_RESPONSE",
                            "payload": {"conversationId": child_id, "tag": tag},
                        }
                    )
                else:
                    rows.append({"type": "EVENT", "n": index, "tag": tag})
            elif index == 0:
                rows.append({"type": "session_meta", "payload": {"id": child_id}})
            else:
                rows.append({"type": "event_msg", "n": index, "tag": tag})
        return "".join(json.dumps(row) + "\n" for row in rows).encode("utf-8")

    def put_transcript(self, child_id, data=None, name=None, count=3, tag="v1") -> Path:
        path = self.transcript_file(child_id, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(
            data if data is not None else self.transcript_lines(child_id, count, tag)
        )
        return path

    def backup_file(self, child_id="child-1", **kw) -> Path:
        return self.state_path(**kw).parent / "backups" / f"{child_id}.jsonl"

    def _fake_processes(self) -> None:
        def run_child(argv, data, cwd, timeout):
            out, code = stub_main(str(self.stubs), argv[1:], data, str(cwd))
            return process.ChildResult(code, out, b"")

        def git(root, *args):
            if args[:2] == ("rev-parse", "--show-toplevel"):
                return subprocess.CompletedProcess(
                    args, 0, str(self.root).encode(), b""
                )
            ignored = (
                (self.root / ".harness/state/skills/.gitignore")
                .read_text(encoding="utf-8")
                .startswith("*")
            )
            return subprocess.CompletedProcess(args, 0 if ignored else 1, b"", b"")

        for name, fake in (("_run_child", run_child), ("_git", git)):
            patcher = mock.patch.object(
                service if name == "_run_child" else history, name, fake
            )
            patcher.start()
            self._stack.callback(patcher.stop)

    def write_gitignore(self, ignore: bool) -> None:
        folder = self.root / ".harness/state" / "skills"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / ".gitignore").write_text(
            "*\n!.gitignore\n" if ignore else "", encoding="utf-8"
        )

    def scenario(self, calls, version="stub 9.9.9") -> None:
        """場面の列を差し替える。以後の呼出しは、この時点からの順番で場面を選ぶ。"""
        offset = len(self.calls()) if hasattr(self, "base") else 0
        (self.stubs / "scenario.json").write_text(
            json.dumps({"calls": calls, "version": version, "offset": offset}),
            encoding="utf-8",
        )

    def calls(self) -> list[dict]:
        log = self.stubs / "calls.jsonl"
        if not log.exists():
            return []
        rows = [
            json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()
        ]
        return [row for row in rows if row["event"] == "start"]

    def rows(self) -> list[dict]:
        log = self.stubs / "calls.jsonl"
        return [
            json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()
        ]

    def send(
        self,
        text=REQUEST,
        kind="request",
        topic="theme-a",
        parent="parent-1",
        extra=(),
        now=None,
        timeout="30",
        lock_timeout="5",
    ):
        request = self.stubs / f"request-{next(self.counter)}.txt"
        request.write_bytes(text.encode("utf-8"))
        argv = [
            "send",
            "--caller",
            self.caller,
            "--topic",
            topic,
            "--request-file",
            str(request),
            "--kind",
            kind,
            "--candidate-id",
            "fixture-id",
            "--timeout",
            timeout,
            "--lock-timeout",
            lock_timeout,
        ]
        if parent is not None:
            argv += ["--parent-id", parent]
        if self._explicit_target is not None and "--target" not in extra:
            argv += ["--target", self._explicit_target]
        return dispatch.run(argv + list(extra), cwd=self.root, now=now)

    def topic_files(self) -> list[Path]:
        return sorted(self.base.rglob("*.md")) if self.base.exists() else []

    def state_path(self, parent="parent-1", topic="theme-a") -> Path:
        found = list(self.base.glob(f"*/*/{parent}/{self.dir.target}/{topic}.md"))
        self.test.assertEqual(len(found), 1, found)
        return found[0]

    def state(self, **kw) -> tuple[dict, str]:
        text = self.state_path(**kw).read_text(encoding="utf-8")
        self.test.assertNotIn(chr(0xFFFD), text)
        return history.parse_state(text)[0], text

    def last_result(self, **kw) -> str:
        text = self.state_path(**kw).read_text(encoding="utf-8")
        return history._last_turn(history.parse_state(text)[1])["result"]

    def start(self, calls) -> tuple[int, dict]:
        """プリフライトと本題まで成功させた状態にする。"""
        self.scenario(calls)
        code, result = self.send()
        self.test.assertEqual(code, 0, result)
        return code, result


class DirectionalCase(unittest.TestCase):
    def each(self, real=False):
        for caller in CALLERS:
            with self.subTest(caller=caller):
                yield Env(self, caller, real=real)


class D1SelectionAndInstructions(DirectionalCase):
    def test_candidate_id_required_and_old_override_rejected(self):
        code, result = dispatch.run(["send", "--caller", "codex", "--topic", "x", "--request-file", "x"])
        self.assertEqual(code, 2)
        self.assertIs(result["sent"], False)
        code, _ = dispatch.run(["detect", "--caller", "codex", "--child-exe", "x"])
        self.assertEqual(code, 2)

    def test_changed_candidate_between_preflight_and_main(self):
        for env in self.each():
            env.scenario([env.dir.preflight(), env.dir.reply()])
            original = discovery.discover
            count = 0
            def changing(target, root):
                nonlocal count
                count += 1
                return original(target, root) if count < 4 else ([], [])
            with mock.patch.object(discovery, "discover", changing):
                code, result = env.send()
            self.assertEqual(code, 3)
            self.assertEqual(result["status"], "main_not_sent")
            self.assertEqual(len(env.calls()), 1)

    def test_legacy_history_requires_manual_restart_for_auto(self):
        for env in self.each():
            env.scenario([env.dir.preflight(), env.dir.reply(), env.dir.reply(), env.dir.reply()])
            env.send()
            path = env.state_path()
            text = path.read_text(encoding="utf-8")
            path.write_bytes(text.replace('candidate_id: fixture-id\n', '').encode("utf-8"))
            code, _ = env.send(kind="auto")
            self.assertEqual(code, 2)
            self.assertEqual(len(env.calls()), 2)
            self.assertEqual(env.send(kind="request")[0], 0)
            self.assertEqual(env.send(kind="auto")[0], 0)

    def test_updated_candidate_requires_manual_request_before_auto(self):
        for env in self.each():
            env.scenario([env.dir.preflight(), env.dir.reply(), env.dir.reply(), env.dir.reply()])
            self.assertEqual(env.send()[0], 0)
            path = env.state_path()
            before = path.read_bytes()
            self.assertEqual(env.state()[0]["candidate_id"], "fixture-id")
            self.assertEqual(len(env.calls()), 2)
            original = discovery.discover

            def changed(target, root):
                candidates, errors = original(target, root)
                return [{**c, "id": "new-id"} for c in candidates], errors

            with mock.patch.object(discovery, "discover", changed):
                for selected in ("fixture-id", "new-id"):
                    code, result = env.send(kind="auto", extra=["--candidate-id", selected])
                    self.assertEqual(code, 2)
                    self.assertIs(result["sent"], False)
                    self.assertEqual(len(env.calls()), 2)
                    self.assertEqual(path.read_bytes(), before)
                self.assertEqual(env.send(extra=["--candidate-id", "new-id"])[0], 0)
                self.assertEqual(env.state()[0]["candidate_id"], "new-id")
                self.assertEqual(len(env.calls()), 3)
                self.assertEqual(env.send(kind="auto", extra=["--candidate-id", "new-id"])[0], 0)
                self.assertEqual(len(env.calls()), 4)

    def test_detect_offers_only_the_other_cli_in_both_directions(self):
        for env in self.each():
            code, result = dispatch.run(
                [
                    "detect",
                    "--caller",
                    env.caller,
                ], cwd=env.root
            )
            self.assertEqual(code, 0)
            self.assertEqual(result["target"], env.dir.target)
            self.assertEqual(result["targets"][0]["id"], "fixture-id")

    def test_detect_reports_missing_target(self):
        for env in self.each():
            env.exe = env.stubs / "no-such-cli"
            code, result = dispatch.run(
                [
                    "detect",
                    "--caller",
                    env.caller,
                ], cwd=env.root
            )
            self.assertEqual(code, 0)
            self.assertEqual(result["targets"], [])
            self.assertEqual(result["unavailable"], [env.dir.target])

    def test_same_kind_target_is_refused_before_launch(self):
        for env in self.each():
            env.scenario([env.dir.preflight()])
            code, result = env.send(extra=["--target", env.caller])
            self.assertEqual(code, 2)
            self.assertIs(result["sent"], False)
            self.assertEqual(env.calls(), [])

    def test_explicit_opposite_target_is_accepted(self):
        for env in self.each():
            env.scenario([env.dir.preflight(), env.dir.reply()])
            code, _ = env.send(extra=["--target", env.dir.target])
            self.assertEqual(code, 0)

    def test_missing_child_executable_is_refused(self):
        for env in self.each():
            env.exe = env.stubs / "absent"
            code, _ = env.send()
            self.assertEqual(code, 2)

    def test_first_request_needs_the_five_items(self):
        for env in self.each():
            env.scenario([env.dir.preflight(), env.dir.reply()])
            for name in common.FIVE_ITEMS:
                with self.subTest(missing=name):
                    code, result = env.send(
                        text=REQUEST.replace(f"## {name}", "## 別の見出し")
                    )
                    self.assertEqual(code, 2)
                    self.assertIn(name, result["message"])
            self.assertEqual(env.calls(), [])

    def test_sent_prompt_has_five_items_and_no_redelegation_instruction(self):
        for env in self.each(real=True):
            env.scenario([env.dir.preflight(), env.dir.reply()])
            code, _ = env.send()
            self.assertEqual(code, 0)
            preflight, main = env.calls()
            for name in common.FIVE_ITEMS:
                self.assertIn(name, main["stdin"])
                self.assertNotIn(name, preflight["stdin"])
            self.assertIn("再委譲", main["stdin"])
            self.assertIn("実セッション ID", main["stdin"])
            self.assertIn("✓", main["stdin"])
            self.assertNotIn("結果を回答する", preflight["stdin"])

    def test_claude_child_is_told_the_time_limit(self):
        for env in self.each(real=True):
            env.scenario([env.dir.preflight(), env.dir.reply()])
            code, _ = env.send()
            self.assertEqual(code, 0)
            preflight, main = env.calls()
            self.assertNotIn("秒の上限", preflight["stdin"])
            if env.dir.target == "claude":
                self.assertIn("秒の上限", main["stdin"])
            else:
                self.assertNotIn("秒の上限", main["stdin"])

    USAGE = {
        "input_tokens": 10,
        "cache_creation_input_tokens": 20,
        "cache_read_input_tokens": 30,
        "output_tokens": 40,
    }

    def parse_claude(self, body: dict, preflight: bool):
        raw = json.dumps(body).encode("utf-8")
        return claude._parse_claude(process.ChildResult(0, raw), preflight)

    def test_claude_usage_note_only_on_main_turns(self):
        base = {"session_id": "child-1", "is_error": False, "subtype": "success",
                "result": "回答です。", "num_turns": 3, "total_cost_usd": 0.5}
        with_usage = self.parse_claude({**base, "usage": self.USAGE}, preflight=False)
        self.assertEqual(len(with_usage.notes), 1)
        self.assertTrue(with_usage.notes[0].startswith("使用量: "))
        for key, value in self.USAGE.items():
            self.assertIn(f"{key}={value}", with_usage.notes[0])
        self.assertIn("num_turns=3", with_usage.notes[0])
        self.assertEqual(self.parse_claude(base, preflight=False).notes, [])
        self.assertEqual(self.parse_claude({**base, "usage": self.USAGE}, preflight=True).notes, [])

    def test_claude_usage_note_reaches_result_notes(self):
        for env in self.each(real=True):
            if env.dir.target != "claude":
                continue
            env.scenario([env.dir.preflight(), env.dir.patch(env.dir.reply(), usage=self.USAGE)])
            code, result = env.send()
            self.assertEqual(code, 0)
            usage_notes = [n for n in result["notes"] if n.startswith("使用量: ")]
            self.assertEqual(len(usage_notes), 1)

    def test_runner_starts_child_directly_in_git_root_and_records_what_was_sent(self):
        for env in self.each(real=True):
            env.scenario([env.dir.preflight(), env.dir.reply()])
            env.send()
            _, text = env.state()
            for call in env.calls():
                self.assertEqual(
                    common._norm_path(call["cwd"]), common._norm_path(str(env.root))
                )
                self.assertIn(call["stdin"], text)

    def test_sub_agent_flags_and_bare_are_never_used(self):
        for env in self.each():
            env.scenario([env.dir.preflight(), env.dir.reply()])
            env.send(
                extra=["--allow-edit", "編集してよい"]
                if env.dir.target == "codex"
                else []
            )
            for call in env.calls():
                self.assertNotIn("--bare", call["argv"])


class D2PreflightVerification(DirectionalCase):
    def test_matching_id_and_cwd_proceed_and_ids_stay_separate(self):
        for env in self.each():
            env.scenario(
                [env.dir.preflight(sid="child-1"), env.dir.reply(sid="child-1")]
            )
            code, _ = env.send(parent="parent-77")
            self.assertEqual(code, 0)
            fm, _ = env.state(parent="parent-77")
            self.assertEqual(fm["caller_session_id"], "parent-77")
            self.assertEqual(fm["target_session_id"], "child-1")

    def test_mismatch_missing_and_unconfirmed_values_stop_before_main(self):
        for env in self.each():
            cases = {
                "回答 ID 不一致": env.dir.preflight(answer_id="other-id"),
                "回答 ID 未確認": env.dir.preflight(answer_id="未確認"),
                "回答 ID 欠損": env.dir.preflight(text="log_path: 未確認\ncwd: {cwd}"),
                "cwd 不一致": env.dir.preflight(cwd="/definitely/not/here"),
                "cwd 未確認": env.dir.preflight(cwd="未確認"),
                "cwd 欠損": env.dir.preflight(
                    text="session_id: child-1\nlog_path: 未確認"
                ),
            }
            for index, (name, scene) in enumerate(cases.items()):
                with self.subTest(case=name):
                    topic = f"theme-{index}"
                    env.scenario([scene, env.dir.reply()])
                    before = len(env.calls())
                    code, result = env.send(topic=topic)
                    self.assertEqual(code, 3, result)
                    self.assertEqual(len(env.calls()) - before, 1)
                    fm, _ = env.state(topic=topic)
                    self.assertEqual(fm["request_number"], 0)
                    self.assertIsNone(fm["target_session_id"])
                    self.assertTrue(
                        env.last_result(topic=topic).startswith(common.MARK_HALT)
                    )
                    # 失敗したテーマは次の送信でも本題を送らない。
                    code, _ = env.send(topic=topic)
                    self.assertEqual(code, 2)
                    self.assertEqual(len(env.calls()) - before, 1)

    def test_cli_output_without_id_stops(self):
        for env in self.each():
            scene = env.dir.preflight()
            if env.dir.target == "claude":
                scene = env.dir.patch(scene, session_id="__omit__")
            else:
                scene = env.dir.preflight(thread=False)
            env.scenario([scene, env.dir.reply()])
            code, _ = env.send()
            self.assertEqual(code, 3)
            self.assertEqual(len(env.calls()), 1)

    def test_codex_preflight_needs_exactly_one_thread_started(self):
        env = Env(self, "claude")
        scene = env.dir.preflight()
        scene["codex"]["extra"] = [{"type": "thread.started", "thread_id": "child-2"}]
        env.scenario([scene, env.dir.reply()])
        code, _ = env.send()
        self.assertEqual(code, 3)
        self.assertEqual(len(env.calls()), 1)

    def test_preflight_bad_outputs_never_reach_main(self):
        for env in self.each():
            for index, (name, scene) in enumerate(env.dir.bad_outputs()):
                with self.subTest(case=name):
                    env.scenario([scene, env.dir.reply()])
                    before = len(env.calls())
                    code, _ = env.send(topic=f"theme-{index}")
                    self.assertEqual(code, 3)
                    self.assertEqual(len(env.calls()) - before, 1)

    def test_empty_preflight_answer_stops(self):
        for env in self.each():
            env.scenario([env.dir.preflight(text="  "), env.dir.reply()])
            code, _ = env.send()
            self.assertEqual(code, 3)
            self.assertEqual(len(env.calls()), 1)

    def test_timeout_and_interrupt_stop_without_resend(self):
        for env in self.each(real=True):
            env.scenario([env.dir.preflight(sleep=5), env.dir.reply()])
            code, result = env.send(timeout="1")
            self.assertEqual(code, 3, result)
            self.assertEqual(len(env.calls()), 1)
            self.assertIn("タイムアウト", env.last_result())
            env.scenario([env.dir.preflight(), env.dir.reply()])
            with mock.patch.object(
                service, "_run_child", side_effect=KeyboardInterrupt
            ) as child:
                code, _ = env.send(topic="theme-b")
            child.assert_called_once()
            self.assertEqual(child.call_args.args[2], env.root)
            self.assertEqual(code, 3)
            self.assertIn("中断", env.last_result(topic="theme-b"))

    def test_unconfirmed_log_path_keeps_the_verified_id(self):
        for env in self.each():
            env.scenario([env.dir.preflight(log="未確認"), env.dir.reply()])
            code, _ = env.send()
            self.assertEqual(code, 0)
            fm, _ = env.state()
            self.assertEqual(fm["target_session_id"], "child-1")
            self.assertIsNone(fm["target_session_log_path"])

    def test_log_path_is_recorded_only_when_the_file_exists(self):
        for env in self.each():
            real = env.stubs / "session.jsonl"
            real.write_text("{}", encoding="utf-8")
            env.scenario([env.dir.preflight(log=str(real)), env.dir.reply()])
            env.send()
            fm, _ = env.state()
            self.assertEqual(fm["target_session_log_path"], str(real))
            env.scenario(
                [
                    env.dir.preflight(log=str(env.stubs / "guessed.jsonl")),
                    env.dir.reply(),
                ]
            )
            env.send(topic="theme-b")
            fm, _ = env.state(topic="theme-b")
            self.assertIsNone(fm["target_session_log_path"])

    def test_parent_id_from_environment_needs_explicit_flag(self):
        for env in self.each():
            env.scenario([env.dir.preflight(), env.dir.reply()])
            variable = (
                "CODEX_THREAD_ID" if env.caller == "codex" else "CLAUDE_CODE_SESSION_ID"
            )
            with mock.patch.dict(os.environ, {variable: "env-parent-9"}):
                code, _ = env.send(parent=None)
                self.assertEqual(code, 2)
                self.assertEqual(env.calls(), [])
                code, _ = env.send(parent=None, extra=["--parent-id-from-env"])
                self.assertEqual(code, 0)
                self.assertTrue(env.state_path(parent="env-parent-9").exists())
            with mock.patch.dict(os.environ, clear=False):
                os.environ.pop(variable, None)
                code, _ = env.send(
                    parent=None, extra=["--parent-id-from-env"], topic="theme-b"
                )
                self.assertEqual(code, 2)
            code, _ = env.send(
                parent="p-1", extra=["--parent-id-from-env"], topic="theme-c"
            )
            self.assertEqual(code, 2)

    def test_executable_is_not_replaced_by_environment_variables(self):
        env = Env(self, "codex")
        poisoned = {"CLAUDE_EXE": "x", "CLAUDE_CODE_EXE": "x", "CLAUDE": "x"}
        with mock.patch.dict(os.environ, poisoned):
            self.assertEqual(
                registry._resolve_exe("claude", None), shutil.which("claude")
            )
            self.assertEqual(
                registry._resolve_exe("claude", str(env.exe)), str(env.exe)
            )


class D3StateAndSafety(DirectionalCase):
    def test_state_path_front_matter_and_turns(self):
        for env in self.each():
            env.scenario([env.dir.preflight(), env.dir.reply(text="最終回答の本文")])
            env.send(now=lambda: dt.datetime(2026, 1, 5, 10, 0, tzinfo=dt.timezone.utc))
            path = env.state_path()
            self.assertEqual(
                path.relative_to(env.base).as_posix(),
                f"2026/01/parent-1/{env.dir.target}/theme-a.md",
            )
            fm, text = env.state()
            self.assertEqual(list(fm), list(history.FM_KEYS))
            self.assertEqual(fm["caller_agent_type"], common.AGENT_TYPES[env.caller])
            self.assertEqual(
                fm["target_agent_type"], common.AGENT_TYPES[env.dir.target]
            )
            self.assertEqual(
                (
                    fm["request_number"],
                    fm["auto_replies_used"],
                    fm["auto_replies_allowed"],
                ),
                (1, 0, 2),
            )
            turns = history._scan_turns(text)
            self.assertEqual([t["n"] for t in turns], [1, 2])
            self.assertEqual(
                [t["kind"] for t in turns], [common.KIND_PREFLIGHT, common.KIND_MAIN]
            )
            self.assertIn("最終回答の本文", text)
            self.assertIn("- 依頼番号: 0", text)
            self.assertIn("- 依頼番号: 1", text)
            expected = (
                "--permission-mode plan"
                if env.dir.target == "claude"
                else "--sandbox read-only"
            )
            self.assertIn(f"- 権限指定: {expected}", text)
            self.assertNotIn(common.MARK_PENDING, text)

    def test_numeric_and_null_like_ids_round_trip(self):
        for env in self.each():
            env.scenario([env.dir.preflight(sid="12345"), env.dir.reply(sid="12345")])
            self.assertEqual(env.send(parent="987")[0], 0)
            self.assertEqual(env.send(parent="987")[0], 0)
            fm, _ = env.state(parent="987")
            self.assertEqual(
                (fm["caller_session_id"], fm["target_session_id"]), ("987", "12345")
            )

    def test_resume_after_month_change_keeps_first_month(self):
        for env in self.each():
            env.scenario([env.dir.preflight(), env.dir.reply()])
            env.send(
                now=lambda: dt.datetime(2026, 1, 31, 23, 59, tzinfo=dt.timezone.utc)
            )
            first = env.state_path()
            code, _ = env.send(
                now=lambda: dt.datetime(2026, 2, 1, 0, 1, tzinfo=dt.timezone.utc)
            )
            self.assertEqual(code, 0)
            self.assertEqual(env.state_path(), first)
            self.assertEqual(len(env.topic_files()), 1)
            self.assertEqual(len(env.calls()), 3)
            self.assertEqual(env.state()[0]["request_number"], 2)

    def test_same_child_id_is_reused_without_new_preflight(self):
        for env in self.each():
            env.scenario([env.dir.preflight(), env.dir.reply()])
            env.send()
            env.send()
            calls = env.calls()
            self.assertEqual(len(calls), 3)
            self.assertIn("接続確認", calls[0]["stdin"])
            for call in calls[1:]:
                self.assertNotIn("接続確認", call["stdin"])
                self.assertIn("child-1", call["argv"])

    def test_concurrent_requests_are_serialized(self):
        for env in self.each():
            env.scenario([env.dir.preflight(), env.dir.reply(sleep=0.3)])
            self.assertEqual(env.send()[0], 0)
            results = []
            errors = []

            def send(env=env, results=results, errors=errors):
                try:
                    results.append(env.send(text="追加の質問"))
                except BaseException as error:
                    errors.append(repr(error))
                    raise

            threads = [threading.Thread(target=send) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertEqual(
                sorted(code for code, _ in results),
                [0, 0],
                f"results={results!r}, exceptions={errors!r}",
            )
            rows = env.rows()
            starts = [r for r in rows if r["event"] == "start"]
            ends = [r for r in rows if r["event"] == "end"]
            self.assertEqual(len(starts), 4)
            for later, earlier_end in zip(starts[1:], ends[:-1]):
                self.assertGreaterEqual(later["time"], earlier_end["time"])
            fm, text = env.state()
            self.assertEqual(fm["request_number"], 3)
            self.assertEqual([t["n"] for t in history._scan_turns(text)], [1, 2, 3, 4])
            self.assertNotIn(common.MARK_PENDING, text)

    def test_busy_lock_refuses_without_sending(self):
        for env in self.each():
            env.scenario([env.dir.preflight(), env.dir.reply()])
            lock = env.base / ".locks" / "parent-1.lock"
            with history.parent_lock(lock, 1):
                code, _ = env.send(lock_timeout="0.2")
            self.assertEqual(code, 2)
            self.assertEqual(env.calls(), [])

    def test_invalid_topic_and_parent_id_are_refused_before_launch(self):
        for env in self.each():
            env.scenario([env.dir.preflight(), env.dir.reply()])
            for topic in (
                "",
                "A",
                "-a",
                "a/b",
                "../x",
                "a b",
                "a" * 65,
                "a\n",
                "テーマ",
            ):
                with self.subTest(topic=topic):
                    code, _ = env.send(topic=topic)
                    self.assertEqual(code, 2)
            for parent in ("", "../..", "a/b", "a b", "x" * 129, "a\n", "親"):
                with self.subTest(parent=parent):
                    code, _ = env.send(parent=parent)
                    self.assertEqual(code, 2)
            self.assertEqual(env.calls(), [])
            self.assertFalse(env.base.exists())

    def test_valid_boundary_values_are_accepted(self):
        for env in self.each():
            env.scenario([env.dir.preflight(), env.dir.reply()])
            self.assertEqual(env.send(topic="a" * 64, parent="X" * 128)[0], 0)

    def test_path_outside_state_folder_is_rejected(self):
        env = Env(self, "codex")
        with self.assertRaises(common.Refused):
            history._ensure_inside(env.base, env.base / ".." / "escape.md")
        history._ensure_inside(
            env.base, env.base / "2026" / "01" / "p" / "claude" / "t.md"
        )

    def test_storage_that_is_not_git_ignored_is_refused(self):
        for env in self.each(real=True):
            env.write_gitignore(False)
            env.scenario([env.dir.preflight(), env.dir.reply()])
            code, result = env.send()
            self.assertEqual(code, 2)
            self.assertIn("Git 管理外", result["message"])
            self.assertEqual(env.calls(), [])

    def test_unwritable_storage_means_nothing_is_sent(self):
        for env in self.each():
            env.base.parent.mkdir(parents=True, exist_ok=True)
            env.base.write_text("a file where the folder should be", encoding="utf-8")
            env.scenario([env.dir.preflight(), env.dir.reply()])
            code, result = env.send()
            self.assertEqual(code, 2)
            self.assertIs(result["sent"], False)
            self.assertEqual(env.calls(), [])

    def test_save_failure_before_send_means_nothing_is_sent(self):
        for env in self.each():
            env.scenario([env.dir.preflight(), env.dir.reply()])
            with mock.patch.object(
                history, "_atomic_write", side_effect=OSError("disk full")
            ) as write:
                code, result = env.send()
            write.assert_called_once()
            path = write.call_args.args[0]
            self.assertEqual(path.name, "theme-a.md")
            self.assertEqual(path.parent.name, env.dir.target)
            self.assertEqual(path.parent.parent.name, "parent-1")
            self.assertTrue(path.is_relative_to(env.base))
            self.assertEqual(code, 2)
            self.assertIs(result["sent"], False)
            self.assertEqual(env.calls(), [])

    def test_save_failure_after_send_is_reported_without_resend(self):
        for env in self.each():
            real = history._atomic_write
            count = {"n": 0}

            def failing(path, text, fail_at, count=count, real=real):
                count["n"] += 1
                if count["n"] == fail_at:
                    raise OSError("disk full")
                return real(path, text)

            for fail_at, expected_calls in ((2, 1), (4, 2)):
                with self.subTest(fail_at=fail_at):
                    topic = f"theme-{fail_at}"
                    count["n"] = 0
                    before = len(env.calls())
                    env.scenario(
                        [env.dir.preflight(), env.dir.reply(text="保存前に得た回答")]
                    )
                    with mock.patch.object(
                        history,
                        "_atomic_write",
                        lambda p, t, fail_at=fail_at: failing(p, t, fail_at),
                    ):
                        code, result = env.send(topic=topic)
                    self.assertEqual(count["n"], fail_at)
                    self.assertEqual(code, 4, result)
                    self.assertEqual(result["status"], "save_failed")
                    self.assertEqual(len(env.calls()) - before, expected_calls)
                    if fail_at == 4:
                        self.assertEqual(result["answer"], "保存前に得た回答")
                        self.assertIn(
                            common.MARK_PENDING,
                            env.state_path(topic=topic).read_text(encoding="utf-8"),
                        )
                    # 送信後の失敗は、次の自動返信も止める（結果が不明なため）。
                    code, _ = env.send(topic=topic, kind="auto")
                    self.assertEqual(code, 2)

    def test_atomic_write_keeps_the_old_file_when_replace_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "state.md"
            target.write_text("old", encoding="utf-8")
            with (
                mock.patch.object(history.os, "replace", side_effect=OSError("boom")),
                self.assertRaises(OSError),
            ):
                history._atomic_write(target, "new")
            self.assertEqual(target.read_text(encoding="utf-8"), "old")
            self.assertEqual([p.name for p in Path(tmp).iterdir()], ["state.md"])
            history._atomic_write(target, "新しい内容")
            self.assertEqual(target.read_text(encoding="utf-8"), "新しい内容")

    def test_request_text_that_looks_like_history_does_not_confuse_the_parser(self):
        for env in self.each():
            tricky = (
                REQUEST
                + "~~~\n## ターン 99\n- 結果: [停止] 偽の結果\n~~~\n- 結果: [ID不一致] 偽\n"
            )
            env.scenario(
                [
                    env.dir.preflight(),
                    env.dir.reply(text="~~~\n- 結果: [停止] 回答内の偽\n"),
                ]
            )
            self.assertEqual(env.send(text=tricky)[0], 0)
            self.assertEqual(
                [t["n"] for t in history._scan_turns(env.state()[1])], [1, 2]
            )
            self.assertTrue(env.last_result().startswith("成功"))
            self.assertEqual(env.send(kind="auto", text="続き")[0], 0)

    def test_temporary_last_message_files_are_removed(self):
        env = Env(self, "claude", real=True)
        env.scenario([env.dir.preflight(), env.dir.reply()])
        env.send()
        for call in env.calls():
            self.assertIn("last_message_path", call)
            self.assertFalse(Path(call["last_message_path"]).exists())
            self.assertFalse(Path(call["last_message_path"]).parent.exists())

    def test_non_ascii_input_reaches_child_as_utf8_and_is_stored(self):
        for env in self.each(real=True):
            env.scenario([env.dir.preflight(), env.dir.reply(text="了解しました。")])
            env.send(text=REQUEST + "- 例: ひらがな・漢字・絵文字🙂\n")
            main = env.calls()[1]
            self.assertIn("ひらがな・漢字・絵文字🙂", main["stdin"])
            self.assertIn("ひらがな・漢字・絵文字🙂", env.state()[1])


class D4RetryAndReplyLimits(DirectionalCase):
    def test_resume_failures_stop_without_new_preflight_or_resend(self):
        for env in self.each():
            env.scenario([env.dir.preflight()])
            bad = env.dir.bad_outputs()
            vanished = env.dir.reply(
                text="No conversation found with that session ID", exit=1
            )
            if env.dir.target == "claude":
                vanished = env.dir.patch(vanished, is_error=True)
            bad.append(("対象消失の疑い", vanished))
            for index, (name, scene) in enumerate(bad):
                with self.subTest(case=name):
                    topic = f"theme-{index}"
                    env.scenario([env.dir.preflight(), env.dir.reply(), scene])
                    self.assertEqual(env.send(topic=topic)[0], 0)
                    before = len(env.calls())
                    code, result = env.send(topic=topic, text="次の質問")
                    self.assertEqual(code, 3, result)
                    self.assertEqual(result["sent"], "unknown")
                    self.assertEqual(len(env.calls()) - before, 1)
                    self.assertTrue(
                        env.last_result(topic=topic).startswith(common.MARK_HALT)
                    )
                    fm, _ = env.state(topic=topic)
                    self.assertEqual(fm["target_session_id"], "child-1")
                    code, _ = env.send(topic=topic, kind="auto", text="自動返信")
                    self.assertEqual(code, 2)
                    self.assertEqual(len(env.calls()) - before, 1)

    def test_id_mismatch_on_resume_stops_everything_for_the_theme(self):
        for env in self.each():
            env.scenario(
                [env.dir.preflight(), env.dir.reply(), env.dir.reply(sid="other-id")]
            )
            env.send()
            before = len(env.calls())
            code, _ = env.send(text="続き")
            self.assertEqual(code, 3)
            self.assertTrue(env.last_result().startswith(common.MARK_MISMATCH))
            self.assertEqual(env.state()[0]["target_session_id"], "child-1")
            for kind in ("auto", "request"):
                self.assertEqual(env.send(kind=kind, text="さらに")[0], 2)
            self.assertEqual(len(env.calls()) - before, 1)

    def test_missing_id_on_resume(self):
        for env in self.each():
            if env.dir.target == "claude":
                lost = env.dir.patch(env.dir.reply(), session_id="__omit__")
            else:
                lost = env.dir.reply(thread=False)
            env.scenario([env.dir.preflight(), env.dir.reply(), lost])
            env.send()
            code, result = env.send(text="続き")
            if env.dir.target == "claude":
                self.assertEqual(code, 3)  # Claude は session_id 欠損を失敗として扱う
                continue
            self.assertEqual(code, 0)
            self.assertIs(result["id_confirmed"], False)
            self.assertTrue(env.last_result().startswith(common.MARK_UNCONFIRMED))
            self.assertEqual(env.send(kind="auto", text="自動")[0], 2)
            self.assertEqual(env.send(text="手動")[0], 2)
            env.scenario([env.dir.reply()])
            self.assertEqual(
                env.send(text="手動", extra=["--ack-unconfirmed-id"])[0], 0
            )
            self.assertEqual(env.send(kind="auto", text="自動")[0], 0)

    def test_two_auto_replies_then_a_third_needs_user_permission(self):
        for env in self.each():
            env.scenario(
                [
                    env.dir.preflight(),
                    env.dir.reply(),
                    env.dir.reply(probe=True),
                    env.dir.reply(probe=True),
                    env.dir.reply(probe=True),
                    env.dir.reply(probe=True),
                ]
            )
            env.send()
            self.assertEqual(env.send(kind="auto", text="自動1")[0], 0)
            self.assertIn(
                "auto_replies_used: 1", env.calls()[2]["probe"][0]
            )  # 送信前に枠を消費している
            self.assertEqual(env.send(kind="auto", text="自動2")[0], 0)
            self.assertIn("auto_replies_used: 2", env.calls()[3]["probe"][0])
            before = len(env.calls())
            code, _ = env.send(kind="auto", text="自動3")
            self.assertEqual(code, 2)
            self.assertEqual(len(env.calls()), before)
            code, _ = env.send(
                kind="auto", text="自動3", extra=["--extra-permission", ""]
            )
            self.assertEqual(code, 2)
            permission = "もう2回続けてよい"
            code, _ = env.send(
                kind="auto", text="自動3", extra=["--extra-permission", permission]
            )
            self.assertEqual(code, 0)
            probe = env.calls()[4]["probe"][0]
            self.assertIn("auto_replies_allowed: 4", probe)
            self.assertIn(
                permission, probe
            )  # 許可の記録と枠の消費を保存してから送信する
            fm, text = env.state()
            self.assertEqual(
                (fm["auto_replies_used"], fm["auto_replies_allowed"]), (3, 4)
            )
            self.assertEqual(text.count(permission), 1)
            self.assertEqual(env.send(kind="auto", text="自動4")[0], 0)
            self.assertEqual(env.send(kind="auto", text="自動5")[0], 2)

    def test_manual_request_resets_the_quota_and_numbers_the_request(self):
        for env in self.each():
            env.scenario([env.dir.preflight(), env.dir.reply()])
            env.send()
            env.send(kind="auto", text="自動")
            self.assertEqual(env.state()[0]["auto_replies_used"], 1)
            env.send(text="手動の後続")
            fm, text = env.state()
            self.assertEqual(
                (
                    fm["request_number"],
                    fm["auto_replies_used"],
                    fm["auto_replies_allowed"],
                ),
                (2, 0, 2),
            )
            kinds = [t["kind"] for t in history._scan_turns(text)]
            self.assertEqual(
                kinds,
                [
                    common.KIND_PREFLIGHT,
                    common.KIND_MAIN,
                    common.KIND_AUTO,
                    common.KIND_MANUAL,
                ],
            )

    def test_extra_permission_is_refused_when_quota_remains_or_for_manual(self):
        for env in self.each():
            env.scenario([env.dir.preflight(), env.dir.reply()])
            env.send()
            before = len(env.calls())
            self.assertEqual(
                env.send(kind="auto", text="a", extra=["--extra-permission", "許可"])[
                    0
                ],
                2,
            )
            self.assertEqual(
                env.send(
                    kind="request", text="b", extra=["--extra-permission", "許可"]
                )[0],
                2,
            )
            self.assertEqual(len(env.calls()), before)

    def test_auto_reply_needs_an_existing_theme(self):
        for env in self.each():
            env.scenario([env.dir.preflight(), env.dir.reply()])
            self.assertEqual(env.send(kind="auto")[0], 2)
            self.assertEqual(env.calls(), [])


class K6Permissions(DirectionalCase):
    def test_permission_flags_per_turn(self):
        for env in self.each(real=True):
            env.scenario([env.dir.preflight(), env.dir.reply()])
            env.send()
            preflight, main = env.calls()
            if env.dir.target == "claude":
                self.assertEqual(
                    preflight["argv"][:3], ["-p", "--output-format", "json"]
                )
                self.assertIn("--permission-mode", preflight["argv"])
                self.assertIn("plan", preflight["argv"])
                self.assertNotIn("--resume", preflight["argv"])
                self.assertNotIn("--permission-mode", main["argv"])
                self.assertEqual(
                    main["argv"][main["argv"].index("--resume") + 1], "child-1"
                )
            else:
                self.assertEqual(
                    preflight["argv"][:3], ["exec", "--sandbox", "read-only"]
                )
                self.assertNotIn("resume", preflight["argv"])
                self.assertEqual(preflight["argv"][-1], "-")
                self.assertEqual(main["argv"][:3], ["exec", "--sandbox", "read-only"])
                self.assertLess(
                    main["argv"].index("--sandbox"), main["argv"].index("resume")
                )
                self.assertEqual(main["argv"][-2:], ["child-1", "-"])
                self.assertIn("--json", main["argv"])

    def test_workspace_write_only_with_user_permission_text(self):
        env = Env(self, "claude")
        permission = "この依頼ではファイルを編集してよい"
        env.scenario([env.dir.preflight(), env.dir.reply()])
        self.assertEqual(env.send(extra=["--allow-edit", permission])[0], 0)
        preflight, main = env.calls()
        self.assertIn("read-only", preflight["argv"])
        self.assertEqual(main["argv"][2], "workspace-write")
        self.assertIn(f"（ユーザー許可の原文: {permission}）", env.state()[1])
        self.assertEqual(env.send(text="次の質問")[0], 0)
        self.assertEqual(env.calls()[2]["argv"][2], "read-only")
        self.assertEqual(env.send(extra=["--allow-edit", "  "], text="別")[0], 2)

    def test_allow_edit_is_refused_for_a_claude_child(self):
        env = Env(self, "codex")
        env.scenario([env.dir.preflight(), env.dir.reply()])
        self.assertEqual(env.send(extra=["--allow-edit", "許可"])[0], 2)
        self.assertEqual(env.calls(), [])


class ClaudeEditAllowance(unittest.TestCase):
    """親が Codex・子が Claude Code のときの、単一ファイルの編集許可（計画 K1〜K8、D1・D2）。"""

    PERMISSION = "notes/plan.md だけ編集してよい"

    def env(self, real=False) -> Env:
        return Env(self, "codex", real=real)

    def put(self, env, rel, text="内容") -> Path:
        path = env.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def extra(self, rel, text=None):
        return ["--allow-edit", text or self.PERMISSION, "--edit-path", rel]

    def write_deny(self, env, data) -> Path:
        path = env.root / claude.EDIT_DENY_REL
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(
            data
            if isinstance(data, bytes)
            else json.dumps(data, ensure_ascii=False).encode("utf-8")
        )
        return path

    def deny_data(self, *items):
        return {"schema_version": 1, "deny": list(items)}

    def history_argv(self, text):
        prefix = "- 実行引数: "
        lines = [
            line[len(prefix) :] for line in text.splitlines() if line.startswith(prefix)
        ]
        return [json.loads(line) for line in lines]

    def assert_refused_unsent(self, env, extra, message="", **kw):
        code, result = env.send(extra=extra, **kw)
        self.assertEqual(code, 2, (extra, result))
        self.assertEqual(result["status"], "refused")
        self.assertIs(result["sent"], False)
        self.assertEqual(env.calls(), [], (extra, result))
        self.assertFalse(env.base.exists(), extra)
        if message:
            self.assertIn(message, result["message"])
        return result

    # ---- D1: 当該送信だけに許可と実 argv が付き、送信前に履歴へ残る

    def test_new_theme_main_gets_the_allowance_and_the_history_is_saved_before_sending(
        self,
    ):
        env = self.env()
        self.put(env, "notes/plan.md")
        env.scenario([env.dir.preflight(), env.dir.reply(probe=True)])
        code, result = env.send(extra=self.extra("notes/plan.md"))
        self.assertEqual(code, 0, result)
        preflight, main = env.calls()
        self.assertNotIn("--allowedTools", preflight["argv"])
        self.assertEqual(
            preflight["argv"][:5],
            ["-p", "--output-format", "json", "--permission-mode", "plan"],
        )
        self.assertEqual(
            main["argv"],
            [
                "-p",
                "--output-format",
                "json",
                "--resume",
                "child-1",
                "--allowedTools",
                "Edit(/notes/plan.md)",
            ],
        )
        self.assertNotIn("--permission-mode", main["argv"])
        # 送信中（結果が未記録）の履歴に、許可の原文・権限指定・実 argv がある。
        pending = main["probe"][0]
        self.assertIn(common.MARK_PENDING, pending)
        self.assertIn(f"（ユーザー許可の原文: {self.PERMISSION}）", pending)
        self.assertIn(
            "- 権限指定: --allowedTools Edit(/notes/plan.md)（ユーザー許可の原文:",
            pending,
        )
        self.assertEqual(self.history_argv(pending)[-1], ["claude"] + main["argv"])
        self.assertEqual(self.history_argv(pending)[0], ["claude"] + preflight["argv"])
        # 実行ファイルの絶対パスは履歴に残さない（K8）。
        self.assertNotIn(str(env.exe), env.state()[1])
        self.assertNotIn(str(env.stubs), env.state()[1])

    def test_allowance_is_not_carried_to_the_next_manual_request_or_to_auto_replies(
        self,
    ):
        env = self.env()
        self.put(env, "notes/plan.md")
        env.scenario([env.dir.preflight(), env.dir.reply()])
        self.assertEqual(env.send(extra=self.extra("notes/plan.md"))[0], 0)
        self.assertEqual(env.send(text="次の質問")[0], 0)
        self.assertEqual(env.send(kind="auto", text="自動")[0], 0)
        later = env.calls()[2:]
        for call in later:
            self.assertNotIn("--allowedTools", call["argv"])
        self.assertIn("- 権限指定: 指定なし（既存設定）", env.state()[1])
        # 自動返信に許可は付けられない。
        before = len(env.calls())
        self.assertEqual(
            env.send(kind="auto", text="自動", extra=self.extra("notes/plan.md"))[0], 2
        )
        self.assertEqual(len(env.calls()), before)

    def test_manual_follow_up_on_an_existing_theme_carries_the_allowance_once(self):
        env = self.env()
        self.put(env, "notes/plan.md")
        self.put(env, "notes/other.md")
        env.scenario(
            [
                env.dir.preflight(),
                env.dir.reply(),
                env.dir.reply(probe=True),
                env.dir.reply(),
            ]
        )
        self.assertEqual(env.send()[0], 0)
        code, result = env.send(
            text="続きの依頼",
            extra=self.extra("notes/other.md", "other.md も編集してよい"),
        )
        self.assertEqual(code, 0, result)
        follow = env.calls()[2]
        self.assertEqual(
            follow["argv"],
            [
                "-p",
                "--output-format",
                "json",
                "--resume",
                "child-1",
                "--allowedTools",
                "Edit(/notes/other.md)",
            ],
        )
        self.assertEqual(
            self.history_argv(follow["probe"][0])[-1], ["claude"] + follow["argv"]
        )
        self.assertIn("other.md も編集してよい", follow["probe"][0])
        self.assertEqual(env.state()[0]["request_number"], 2)
        self.assertEqual(env.send(text="さらに")[0], 0)
        self.assertNotIn("--allowedTools", env.calls()[3]["argv"])

    def test_path_with_spaces_and_japanese_arrives_as_one_argument(self):
        env = self.env(real=True)
        self.put(env, "メモ 置き場/日本語 ファイル.md")
        env.scenario([env.dir.preflight(), env.dir.reply()])
        code, result = env.send(extra=self.extra("メモ 置き場/日本語 ファイル.md"))
        self.assertEqual(code, 0, result)
        argv = env.calls()[1]["argv"]
        self.assertEqual(
            argv[argv.index("--allowedTools") + 1],
            "Edit(/メモ 置き場/日本語 ファイル.md)",
        )
        self.assertEqual(argv.count("--allowedTools"), 1)
        self.assertIn("Edit(/メモ 置き場/日本語 ファイル.md)", env.state()[1])

    def test_new_file_with_an_existing_parent_is_allowed(self):
        env = self.env()
        (env.root / "notes").mkdir()
        env.scenario([env.dir.preflight(), env.dir.reply()])
        self.assertEqual(env.send(extra=self.extra("notes/new.md"))[0], 0)
        env.scenario([env.dir.preflight(), env.dir.reply()])
        self.assertEqual(env.send(extra=self.extra("top.md"), topic="theme-b")[0], 0)

    def test_save_failure_before_the_edit_turn_means_nothing_is_sent(self):
        env = self.env()
        self.put(env, "notes/plan.md")
        env.scenario([env.dir.preflight(), env.dir.reply()])
        self.assertEqual(env.send()[0], 0)
        before = len(env.calls())
        with mock.patch.object(
            history, "_atomic_write", side_effect=OSError("disk full")
        ):
            code, result = env.send(text="続き", extra=self.extra("notes/plan.md"))
        self.assertEqual(code, 2)
        self.assertIs(result["sent"], False)
        self.assertEqual(len(env.calls()), before)

    # ---- D2: 引数の組・重複・自動返信・Codex 宛て

    def test_mismatched_duplicate_empty_and_auto_arguments_are_refused_before_launch(
        self,
    ):
        env = self.env()
        self.put(env, "notes/plan.md")
        env.scenario([env.dir.preflight(), env.dir.reply()])
        cases = {
            "許可だけ": ["--allow-edit", "許可"],
            "パスだけ": ["--edit-path", "notes/plan.md"],
            "許可が重複": [
                "--allow-edit",
                "許可",
                "--allow-edit",
                "許可2",
                "--edit-path",
                "notes/plan.md",
            ],
            "パスが重複": [
                "--allow-edit",
                "許可",
                "--edit-path",
                "notes/plan.md",
                "--edit-path",
                "notes/plan.md",
            ],
            "許可が空白": ["--allow-edit", "  ", "--edit-path", "notes/plan.md"],
            "許可が空": ["--allow-edit", "", "--edit-path", "notes/plan.md"],
            "パスが空": ["--allow-edit", "許可", "--edit-path", ""],
        }
        for name, extra in cases.items():
            with self.subTest(case=name):
                self.assert_refused_unsent(env, extra)
        with self.subTest(case="新規テーマの自動返信"):
            self.assert_refused_unsent(env, self.extra("notes/plan.md"), kind="auto")

    def test_codex_target_keeps_allow_edit_and_refuses_edit_path(self):
        env = Env(self, "claude")
        env.scenario([env.dir.preflight(), env.dir.reply()])
        code, _ = env.send(extra=["--allow-edit", "許可", "--edit-path", "a.md"])
        self.assertEqual(code, 2)
        self.assertEqual(env.calls(), [])
        code, _ = env.send(extra=["--edit-path", "a.md"])
        self.assertEqual(code, 2)
        # 従来どおり、重複指定は最後の値を使う。
        code, _ = env.send(extra=["--allow-edit", "最初", "--allow-edit", "最後"])
        self.assertEqual(code, 0)
        self.assertIn("（ユーザー許可の原文: 最後）", env.state()[1])
        self.assertNotIn("最初", env.state()[1])
        main = env.calls()[1]
        self.assertEqual(main["argv"][:3], ["exec", "--sandbox", "workspace-write"])
        shown = self.history_argv(env.state()[1])
        self.assertEqual(shown[1][0], "codex")
        self.assertIn("<last-message-file>", shown[1])
        self.assertNotIn(main["last_message_path"], env.state()[1])
        # 自動返信での --allow-edit も拒否される。
        before = len(env.calls())
        code, result = env.send(
            kind="auto", text="自動", extra=["--allow-edit", "許可"]
        )
        self.assertEqual(code, 2, result)
        self.assertIs(result["sent"], False)
        self.assertEqual(len(env.calls()), before)

    def test_claude_without_the_options_is_unchanged(self):
        env = self.env()
        env.scenario([env.dir.preflight(), env.dir.reply()])
        self.assertEqual(env.send()[0], 0)
        main = env.calls()[1]
        self.assertEqual(
            main["argv"], ["-p", "--output-format", "json", "--resume", "child-1"]
        )

    def test_path_rules_refuse_unsafe_input_before_any_launch(self):
        env = self.env()
        env.scenario([env.dir.preflight(), env.dir.reply()])
        bad = [
            "/abs.md",
            "C:/x.md",
            "c:x.md",
            "C:\\x.md",
            "\\\\srv\\share\\x.md",
            "//srv/share/x.md",
            "a\\b.md",
            "./a.md",
            "a/./b.md",
            "../x.md",
            "a/../b.md",
            "a//b.md",
            "a/",
            ".",
            "..",
            " ",
            " a.md",
            "a.md ",
            "a /b.md",
            "a.",
            "dir/a.",
            "dir./a.md",
            "a*.md",
            "a?.md",
            "a[1].md",
            "a(1).md",
            "a'b.md",
            'a"b.md',
            "a,b.md",
            "a:b.md",
            "a\nb.md",
            "a\tb.md",
            "a\x00b.md",
            "~/x.md",
            "$HOME/x.md",
            "%TEMP%/x.md",
            "!x.md",
            "#x.md",
            "a;b.md",
            "a&b.md",
            "a|b.md",
            "a<b.md",
            "a`b.md",
            "a{b}.md",
            "a=b.md",
            "a+b.md",
            "a/b/*",
            "NUL",
            "nul.txt",
            "dir/CON",
            "com1.log",
            "Lpt9.x",
            "AUX .md",
            "prn",
            "dir/NUL.tar.gz",
            "COM\u00b9.txt",
            "絵文字🙂.md",
            "a\u3000b.md",
            "a\u200bb.md",
        ]
        for value in bad:
            with self.subTest(path=value):
                self.assert_refused_unsent(env, self.extra(value))

    def test_path_rules_are_checked_as_strings_on_every_os(self):
        for value in (
            "C:/x",
            "C:\\x",
            "\\\\srv\\share",
            "a\\b",
            "NUL.txt",
            "nul",
            "x/COM3.md",
            "..",
            "a//b",
        ):
            with self.subTest(path=value), self.assertRaises(common.Refused):
                claude._normalize_rel(value, "--edit-path")
        for value in (
            "a.md",
            "日本語/ファイル 名.md",
            ".claude-x/y.txt",
            "a-b_c.d/e",
            "ａｂｃ.md",
            "x/console.md",
            "nullable.md",
        ):
            with self.subTest(path=value):
                self.assertEqual(claude._normalize_rel(value, "--edit-path"), value)

    def test_filesystem_rules_refuse_missing_parent_directory_and_special_targets(self):
        env = self.env()
        (env.root / "dir").mkdir()
        self.put(env, "ok.md")
        env.scenario([env.dir.preflight(), env.dir.reply()])
        self.assert_refused_unsent(env, self.extra("missing/new.md"), "親ディレクトリ")
        self.assert_refused_unsent(env, self.extra("dir"), "通常のファイル")
        self.assert_refused_unsent(env, self.extra("ok.md/child.md"), "親ディレクトリ")

    def test_links_are_refused(self):
        env = self.env()
        self.put(env, "real/file.md")
        outside = Path(tempfile.mkdtemp(prefix="outside-"))
        self.addCleanup(shutil.rmtree, outside, ignore_errors=True)
        (outside / "out.md").write_text("外", encoding="utf-8")
        env.scenario([env.dir.preflight(), env.dir.reply()])

        def link(src, dst, is_dir):
            try:
                os.symlink(src, dst, target_is_directory=is_dir)
                return True
            except (OSError, NotImplementedError):
                pass
            if os.name == "nt" and is_dir:
                done = subprocess.run(
                    ["cmd", "/c", "mklink", "/J", str(dst), str(src)],
                    capture_output=True,
                    check=False,
                )
                return done.returncode == 0
            return False

        cases = [
            (
                "file-link",
                env.root / "link.md",
                env.root / "real" / "file.md",
                False,
                "link.md",
            ),
            (
                "file-link-out",
                env.root / "link-out.md",
                outside / "out.md",
                False,
                "link-out.md",
            ),
            (
                "dir-link-in",
                env.root / "linkdir",
                env.root / "real",
                True,
                "linkdir/file.md",
            ),
            ("dir-link-out", env.root / "linkout", outside, True, "linkout/out.md"),
            (
                "dir-link-new-child",
                env.root / "linkout2",
                outside,
                True,
                "linkout2/new.md",
            ),
        ]
        skipped = []
        for name, where, src, is_dir, rel in cases:
            if not link(src, where, is_dir):
                skipped.append(name)
                continue
            with self.subTest(case=name):
                self.assert_refused_unsent(env, self.extra(rel), "symlink")
        if skipped:
            self.skipTest(
                "リンクを作れない環境（OS の権限不足）のため未確認: "
                + ", ".join(skipped)
            )

    # ---- K5・K6: 拒否リストと一覧ファイル自体

    def test_missing_or_empty_deny_list_denies_nothing_but_the_list_itself(self):
        env = self.env()
        self.put(env, "notes/plan.md")
        env.scenario([env.dir.preflight(), env.dir.reply()])
        self.assertEqual(env.send(extra=self.extra("notes/plan.md"))[0], 0)
        self.write_deny(env, self.deny_data())
        self.assertEqual(env.send(extra=self.extra("notes/plan.md"), text="続き")[0], 0)

    def test_deny_list_matches_files_folders_and_ignores_case_on_every_os(self):
        env = self.env()
        for rel in (
            "secret.md",
            "Docs/a.md",
            "Docs/sub/b.md",
            "open/c.md",
            "docsish/d.md",
        ):
            self.put(env, rel)
        self.write_deny(env, self.deny_data("secret.md", "Docs/", "日本語/", "case.md"))
        env.scenario([env.dir.preflight(), env.dir.reply()])
        for rel in (
            "secret.md",
            "SECRET.MD",
            "Docs/a.md",
            "docs/a.md",
            "DOCS/sub/b.md",
            "docs/new.md",
            "日本語/新規.md",
            "Case.MD",
            "docs",
        ):
            with self.subTest(path=rel):
                self.assert_refused_unsent(env, self.extra(rel), "拒否リスト")
        env.send(extra=self.extra("open/c.md"))
        self.assertEqual(len(env.calls()), 2)
        env.scenario([env.dir.preflight(), env.dir.reply()])
        self.assertEqual(
            env.send(extra=self.extra("docsish/d.md"), topic="theme-b")[0], 0
        )

    def test_deny_list_itself_is_always_refused_including_other_spellings(self):
        env = self.env()
        env.scenario([env.dir.preflight(), env.dir.reply()])
        variants = [
            claude.EDIT_DENY_REL,
            ".agents/skills/Agent-Dispatch/edit-deny.json",
            ".AGENTS/SKILLS/AGENT-DISPATCH/EDIT-DENY.JSON",
        ]
        for setup in ("missing", "exists", "empty-list"):
            if setup == "exists":
                self.write_deny(env, self.deny_data("x.md"))
            elif setup == "empty-list":
                self.write_deny(env, self.deny_data())
            for rel in variants:
                with self.subTest(setup=setup, path=rel):
                    self.assert_refused_unsent(env, self.extra(rel), "edit-deny.json")

    def test_broken_deny_list_refuses_everything(self):
        env = self.env()
        self.put(env, "notes/plan.md")
        env.scenario([env.dir.preflight(), env.dir.reply()])
        broken = {
            "JSON でない": b"{not json",
            "空ファイル": b"",
            "UTF-8 でない": b"\xff\xfe\x00{",
            "配列": b"[]",
            "schema 違い": json.dumps({"schema_version": 2, "deny": []}).encode(),
            "schema が文字列": json.dumps({"schema_version": "1", "deny": []}).encode(),
            "schema が真偽値": json.dumps(
                {"schema_version": True, "deny": []}
            ).encode(),
            "schema 欠損": json.dumps({"deny": []}).encode(),
            "deny 欠損": json.dumps({"schema_version": 1}).encode(),
            "deny が配列でない": json.dumps(
                {"schema_version": 1, "deny": "a.md"}
            ).encode(),
            "項目が文字列でない": json.dumps(
                {"schema_version": 1, "deny": [1]}
            ).encode(),
            "余分なキー": json.dumps(
                {"schema_version": 1, "deny": [], "extra": 1}
            ).encode(),
        }
        for name, data in broken.items():
            with self.subTest(case=name):
                self.write_deny(env, data)
                self.assert_refused_unsent(
                    env, self.extra("notes/plan.md"), "edit-deny.json"
                )
        with self.subTest(case="ディレクトリ"):
            (env.root / claude.EDIT_DENY_REL).unlink()
            (env.root / claude.EDIT_DENY_REL).mkdir()
            self.assert_refused_unsent(
                env, self.extra("notes/plan.md"), "edit-deny.json"
            )

    def test_invalid_deny_items_make_the_list_broken(self):
        env = self.env()
        self.put(env, "notes/plan.md")
        (env.root / "docs").mkdir()
        env.scenario([env.dir.preflight(), env.dir.reply()])
        for item in (
            "a\\b",
            ".\\a",
            "./a",
            "../a",
            "a/../b",
            "",
            "/",
            "//",
            "/abs",
            "a//b",
            "a*",
            "a?",
            "[x]",
            "C:/x",
            "a b ",
            " a",
            "NUL",
            "docs",
        ):
            with self.subTest(item=item):
                self.write_deny(env, self.deny_data(item))
                self.assert_refused_unsent(
                    env,
                    self.extra("notes/plan.md"),
                    "edit-deny.json" if item != "docs" else "フォルダ",
                )
        self.write_deny(env, self.deny_data("docs/"))
        self.assertEqual(env.send(extra=self.extra("notes/plan.md"))[0], 0)

    # ---- コードレビューの軽微な指摘（リンク切れの一覧、NFC、結合文字）

    def test_unreadable_deny_list_path_that_exists_is_refused(self):
        env = self.env()
        self.put(env, "notes/plan.md")
        env.scenario([env.dir.preflight(), env.dir.reply()])
        deny = env.root / claude.EDIT_DENY_REL
        deny.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.symlink(env.root / "no-such-target.json", deny)
        except (OSError, NotImplementedError):
            self.skipTest("symlink を作れない環境（OS の権限不足）のため未確認")
        self.assert_refused_unsent(env, self.extra("notes/plan.md"), "edit-deny.json")

    def test_existing_but_missing_on_read_deny_list_is_refused_without_a_symlink(self):
        env = self.env()
        self.put(env, "notes/plan.md")
        deny = env.root / claude.EDIT_DENY_REL
        real_read, real_lexists = Path.read_bytes, os.path.lexists
        broken = lambda p: p == deny
        with (
            mock.patch.object(
                Path,
                "read_bytes",
                lambda p: (
                    (_ for _ in ()).throw(FileNotFoundError())
                    if broken(p)
                    else real_read(p)
                ),
            ),
            mock.patch.object(
                claude.os.path,
                "lexists",
                lambda p: True if broken(Path(p)) else real_lexists(p),
            ),
            self.assertRaises(common.Refused) as raised,
        ):
            claude._load_edit_deny(env.root)
        self.assertIn("edit-deny.json", str(raised.exception))
        self.assertEqual(
            claude._load_edit_deny(env.root), []
        )  # 本当に無いときは拒否なし

    def test_nfd_and_nfc_spellings_are_compared_as_equal(self):
        import unicodedata

        nfc, nfd = (
            unicodedata.normalize("NFC", "がぎ/ファイル.md"),
            unicodedata.normalize("NFD", "がぎ/ファイル.md"),
        )
        self.assertNotEqual(nfc, nfd)
        env = self.env()
        env.scenario([env.dir.preflight(), env.dir.reply()])
        for item, target in (
            (nfd.split("/")[0] + "/", nfc),
            (nfc.split("/")[0] + "/", nfd),
            (nfd, nfc),
            (nfc, nfd),
        ):
            with self.subTest(item=item, target=target):
                self.write_deny(env, self.deny_data(item))
                self.assert_refused_unsent(env, self.extra(target), "拒否リスト")
        # Edit 規則に渡す綴りは、入力のまま（実ファイル名との一致を変えない）。
        self.assertEqual(claude._normalize_rel(nfd, "--edit-path"), nfd)

    def test_combining_marks_need_a_letter_or_number_before_them(self):
        bad = [
            "\ufe0f.md",
            "a/\ufe0f",
            "\u0301a.md",
            "a \u0301.md",
            "a.\u0301md",
            "a-\ufe0f.md",
            "_\u200d.md",
            "\ufe00",
            "x/\u0301/y.md",
        ]
        for value in bad:
            with self.subTest(path=value), self.assertRaises(common.Refused):
                claude._normalize_rel(value, "--edit-path")
        for value in ("e\u0301.md", "a\ufe0f.md", "1\u0301.md", "e\u0301\u0302.md"):
            with self.subTest(path=value):
                self.assertEqual(claude._normalize_rel(value, "--edit-path"), value)
        env = self.env()
        env.scenario([env.dir.preflight(), env.dir.reply()])
        self.assert_refused_unsent(env, self.extra("\ufe0f.md"))

    # ---- K7: 本題直前の再検証の失敗

    def break_after_preflight(self, mutate):
        """プリフライトの送信が終わった直後（本題の直前の再検証より前）に mutate を実行する。"""
        original = service.DispatchService.send_turn

        def wrapper(theme, kind, prompt, preflight, *args, **kwargs):
            outcome = original(theme, kind, prompt, preflight, *args, **kwargs)
            if preflight:
                mutate()
            return outcome

        return mock.patch.object(service.DispatchService, "send_turn", wrapper)

    def break_after_state_load(self, mutate):
        """既存テーマの履歴を読んだ直後（最初の検査より後、再検証より前）に mutate を実行する。"""
        original = history.ThemeStore.load_state

        def wrapper(theme):
            original(theme)
            mutate()

        return mock.patch.object(history.ThemeStore, "load_state", wrapper)

    def test_failure_before_the_main_after_preflight_is_main_not_sent_and_retryable(
        self,
    ):
        env = self.env()
        plan = self.put(env, "notes/plan.md")
        env.scenario([env.dir.preflight(), env.dir.reply()])
        with self.break_after_preflight(
            lambda: self.write_deny(env, self.deny_data("notes/"))
        ):
            code, result = env.send(extra=self.extra("notes/plan.md"))
        self.assertEqual(code, 3, result)
        self.assertEqual(result["status"], "main_not_sent")
        self.assertEqual(result["sent"], "preflight_only")
        self.assertIn("本題は送っていません", result["message"])
        self.assertNotIn("何も送っていません", result["message"])
        self.assertEqual(len(env.calls()), 1)  # プリフライトだけ
        fm, text = env.state()
        self.assertEqual(
            (fm["request_number"], fm["target_session_id"]), (0, "child-1")
        )
        self.assertEqual(
            [t["kind"] for t in history._scan_turns(text)], [common.KIND_PREFLIGHT]
        )
        # 直さずに再送すると、最初の検査で拒否される（子へは何も送らず、履歴も変わらない）。
        code, result = env.send(extra=self.extra("notes/plan.md"))
        self.assertEqual((code, result["status"]), (2, "refused"))
        self.assertEqual(len(env.calls()), 1)
        # 既存テーマ（request_number 0）で、最初の検査の後に再び壊れても、本題は送らず main_not_sent で返す。
        (env.root / claude.EDIT_DENY_REL).unlink()
        with self.break_after_state_load(
            lambda: self.write_deny(env, self.deny_data("notes/plan.md"))
        ):
            code, result = env.send(extra=self.extra("notes/plan.md"))
        self.assertEqual(
            (code, result["status"], result["sent"]),
            (3, "main_not_sent", "preflight_only"),
        )
        self.assertEqual(len(env.calls()), 1)
        self.assertEqual(env.state()[0]["request_number"], 0)
        # 直したら、同じテーマで本題を送れる（プリフライトは再実行しない）。
        (env.root / claude.EDIT_DENY_REL).unlink()
        code, result = env.send(extra=self.extra("notes/plan.md"))
        self.assertEqual(code, 0, result)
        calls = env.calls()
        self.assertEqual(len(calls), 2)
        self.assertEqual(
            calls[1]["argv"][-2:], ["--allowedTools", "Edit(/notes/plan.md)"]
        )
        self.assertEqual(env.state()[0]["request_number"], 1)
        self.assertTrue(plan.exists())

    def test_replacing_the_target_between_preflight_and_main_never_launches_the_main(
        self,
    ):
        env = self.env()
        plan = self.put(env, "notes/plan.md")

        def swap():
            plan.unlink()
            plan.mkdir()

        env.scenario([env.dir.preflight(), env.dir.reply()])
        with self.break_after_preflight(swap):
            code, result = env.send(extra=self.extra("notes/plan.md"))
        self.assertEqual((code, result["status"]), (3, "main_not_sent"))
        self.assertEqual(len(env.calls()), 1)
        self.assertEqual(env.state()[0]["request_number"], 0)

    def test_failure_before_a_manual_follow_up_is_a_plain_refusal_with_nothing_changed(
        self,
    ):
        env = self.env()
        self.put(env, "notes/plan.md")
        env.scenario([env.dir.preflight(), env.dir.reply()])
        self.assertEqual(env.send()[0], 0)
        before_text = env.state_path().read_text(encoding="utf-8")
        before_calls = len(env.calls())
        deny = lambda: self.write_deny(env, self.deny_data("notes/plan.md"))
        # 最初の検査で拒否される場合と、履歴を読んだ後の再検証で拒否される場合のどちらも同じ結果。
        for name, broken in (
            ("最初の検査", None),
            ("再検証", self.break_after_state_load(deny)),
        ):
            with self.subTest(case=name):
                (env.root / claude.EDIT_DENY_REL).unlink(missing_ok=True)
                if broken is None:
                    deny()
                    code, result = env.send(
                        text="後続", extra=self.extra("notes/plan.md")
                    )
                else:
                    with broken:
                        code, result = env.send(
                            text="後続", extra=self.extra("notes/plan.md")
                        )
                self.assertEqual(code, 2, result)
                self.assertEqual(result["status"], "refused")
                self.assertIs(result["sent"], False)
                self.assertIn("子には何も送っていません", result["message"])
                self.assertEqual(len(env.calls()), before_calls)
                self.assertEqual(
                    env.state_path().read_text(encoding="utf-8"), before_text
                )
                self.assertEqual(env.state()[0]["request_number"], 1)

    def test_refusal_in_the_first_check_leaves_no_state_and_no_launch_for_any_theme_state(
        self,
    ):
        env = self.env()
        self.put(env, "notes/plan.md")
        self.write_deny(env, self.deny_data("notes/plan.md"))
        env.scenario([env.dir.preflight(), env.dir.reply()])
        self.assert_refused_unsent(env, self.extra("notes/plan.md"))
        self.assertEqual(env.topic_files(), [])

    # ---- K8: 履歴の後方互換

    def test_history_without_the_argv_line_still_loads_and_new_turns_add_it(self):
        env = self.env()
        env.scenario([env.dir.preflight(), env.dir.reply()])
        self.assertEqual(env.send()[0], 0)
        path = env.state_path()
        text = path.read_text(encoding="utf-8")
        legacy = "\n".join(
            line for line in text.split("\n") if not line.startswith("- 実行引数: ")
        )
        self.assertNotEqual(legacy, text)
        self.assertNotIn("実行引数", legacy)
        path.write_bytes(legacy.encode("utf-8"))
        _fm, blocks = history.parse_state(legacy)
        self.assertEqual(len(blocks), 2)
        self.assertEqual(history._last_turn(blocks)["kind"], common.KIND_MAIN)
        self.assertEqual(env.send(text="続き")[0], 0)
        shown = self.history_argv(path.read_text(encoding="utf-8"))
        self.assertEqual(len(shown), 1)
        self.assertEqual(shown[0][:2], ["claude", "-p"])
        self.assertEqual(
            [t["n"] for t in history._scan_turns(path.read_text(encoding="utf-8"))],
            [1, 2, 3],
        )

    def test_render_turn_round_trips_with_and_without_argv(self):
        base = {
            "at": "2026-01-01T00:00:00+00:00",
            "kind": common.KIND_MAIN,
            "req": 1,
            "child": "c",
            "perm": "p",
            "sent": "送信",
            "answer": "回答",
            "result": "成功",
        }
        for argv in (None, ["claude", "-p", "--allowedTools", "Edit(/メモ 1/a b.md)"]):
            turn = dict(base) if argv is None else {**base, "argv": argv}
            fm = {
                "schema_version": 1,
                "caller_agent_type": "codex-cli",
                "caller_session_id": "p",
                "topic_key": "t",
                "target_agent_type": "claude-code-cli",
                "target_session_id": "c",
                "target_session_log_path": None,
                "request_number": 1,
                "auto_replies_used": 0,
                "auto_replies_allowed": 2,
                "updated_at": "x",
            }
            text = history.render_state(fm, [history.render_turn(1, turn)])
            parsed_fm, blocks = history.parse_state(text)
            self.assertEqual(parsed_fm, {**fm, "candidate_id": None})
            self.assertEqual(len(blocks), 1)
            self.assertEqual(history._last_turn(blocks)["result"], "成功")
            self.assertEqual(("実行引数" in text), argv is not None)


def link_dir(link: Path, target: Path) -> bool:
    """ディレクトリへのリンク（symlink、Windows では junction）を作る。作れなければ False。"""
    try:
        os.symlink(target, link, target_is_directory=True)
        return True
    except (OSError, NotImplementedError):
        pass
    if os.name == "nt":
        done = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            capture_output=True,
            check=False,
        )
        return done.returncode == 0
    return False


def jan(day=15):
    return lambda: dt.datetime(2026, 1, day, 10, 0, tzinfo=dt.timezone.utc)


def feb(day=1):
    return lambda: dt.datetime(2026, 2, day, 10, 0, tzinfo=dt.timezone.utc)


class HistoryLayout(DirectionalCase):
    """履歴の配置（YYYY/MM/<親ID>/<依頼先>/<テーマ>.md）と親 ID 単位のロック（計画 K1〜K7、D1・D2）。"""

    def put_state(
        self, env, ym, parent="parent-1", dir_target=None, topic="theme-a", **fm
    ) -> Path:
        dir_target = dir_target or env.dir.target
        data = {
            "schema_version": 1,
            "caller_agent_type": common.AGENT_TYPES[env.caller],
            "caller_session_id": parent,
            "topic_key": topic,
            "target_agent_type": common.AGENT_TYPES[dir_target],
            "target_session_id": "seed-child",
            "target_session_log_path": None,
            "request_number": 1,
            "auto_replies_used": 0,
            "auto_replies_allowed": 2,
            "updated_at": "2026-01-01T00:00:00+00:00",
        }
        data.update(fm)
        path = env.base / ym / parent / dir_target / f"{topic}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(history.render_state(data, []).encode("utf-8"))
        return path

    def snapshot(self, env) -> dict:
        return {
            p.relative_to(env.base).as_posix(): p.read_bytes()
            for p in env.base.rglob("*.md")
        }

    def assert_refused_unsent(self, env, message, **kw):
        before = self.snapshot(env)
        calls = len(env.calls())
        code, result = env.send(**kw)
        self.assertEqual(code, 2, result)
        self.assertEqual(result["status"], "refused")
        self.assertIs(result["sent"], False)
        self.assertIn(message, result["message"])
        self.assertEqual(len(env.calls()), calls)
        self.assertEqual(self.snapshot(env), before)
        return result

    # ---- K1: 配置

    def test_state_is_stored_by_parent_and_target_in_both_directions(self):
        for env in self.each():
            env.scenario([env.dir.preflight(), env.dir.reply()])
            code, result = env.send(now=jan())
            self.assertEqual(code, 0, result)
            expected = f"2026/01/parent-1/{env.dir.target}/theme-a.md"
            self.assertEqual(
                result["state_file"],
                f".harness/state/skills/agent-dispatch/{expected}",
            )
            self.assertEqual(
                [p.relative_to(env.base).as_posix() for p in env.topic_files()],
                [expected],
            )
            self.assertEqual(
                sorted(p.name for p in env.base.iterdir()), [".locks", "2026"]
            )
            self.assertTrue((env.base / ".locks" / "parent-1.lock").is_file())

    def test_new_and_existing_themes_keep_the_parents_first_month(self):
        for env in self.each():
            env.scenario([env.dir.preflight(), env.dir.reply()] * 2 + [env.dir.reply()])
            self.assertEqual(env.send(topic="theme-a", now=jan(31))[0], 0)
            self.assertEqual(env.send(topic="theme-b", now=feb())[0], 0)
            self.assertEqual(env.send(topic="theme-a", now=feb(2))[0], 0)
            months = {p.relative_to(env.base).parts[:2] for p in env.topic_files()}
            self.assertEqual(months, {("2026", "01")})
            self.assertEqual(len(env.topic_files()), 2)
            self.assertEqual(env.state(topic="theme-a")[0]["request_number"], 2)
            self.assertFalse((env.base / "2026" / "02").exists())

    def test_empty_parent_uses_the_first_now_call_for_the_month(self):
        for env in self.each():
            env.scenario([env.dir.preflight(), env.dir.reply()])
            calls = []

            def now(calls=calls):
                calls.append(1)
                month = 1 if len(calls) == 1 else 3
                return dt.datetime(2026, month, 5, tzinfo=dt.timezone.utc)

            self.assertEqual(env.send(now=now)[0], 0)
            self.assertEqual(env.state_path().parts[-5:-3], ("2026", "01"))
            self.assertGreater(len(calls), 1)

    def test_other_parent_months_are_independent(self):
        for env in self.each():
            env.scenario([env.dir.preflight(), env.dir.reply()] * 2)
            self.assertEqual(env.send(parent="parent-1", now=jan())[0], 0)
            self.assertEqual(env.send(parent="parent-2", now=feb())[0], 0)
            self.assertEqual(
                env.state_path(parent="parent-2").parts[-5:-3], ("2026", "02")
            )

    def test_both_target_folders_are_scanned_for_the_month(self):
        for env in self.each():
            self.put_state(env, "2026/01", dir_target=env.caller, topic="other-topic")
            env.scenario([env.dir.preflight(), env.dir.reply()])
            self.assertEqual(env.send(now=feb())[0], 0)
            self.assertEqual(env.state_path().parts[-5:-3], ("2026", "01"))

    def test_seeded_theme_from_an_earlier_month_is_continued_not_recreated(self):
        for env in self.each():
            seeded = self.put_state(env, "2025/12")
            env.scenario([env.dir.reply(sid="seed-child")])
            code, result = env.send(now=feb(), text="続き")
            self.assertEqual(code, 0, result)
            self.assertEqual(env.topic_files(), [seeded])
            self.assertEqual(env.state()[0]["request_number"], 2)
            self.assertIn("seed-child", env.calls()[0]["argv"])

    def test_non_history_entries_are_not_scanned(self):
        for env in self.each():
            stray = [
                env.base / "requests" / "x.md",
                env.base / "2026" / "13" / "parent-1" / env.dir.target / "theme-a.md",
                env.base / "2026" / "01" / "parent-1" / "other" / "theme-a.md",
                env.base / "2026" / "01" / "parent-1" / "stray.md",
            ]
            for path in stray:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"not a history")
            env.scenario([env.dir.preflight(), env.dir.reply()])
            self.assertEqual(env.send(now=feb())[0], 0)
            created = env.base / "2026" / "02" / "parent-1" / env.dir.target
            self.assertTrue((created / "theme-a.md").is_file())
            for path in stray:
                self.assertEqual(path.read_bytes(), b"not a history")

    # ---- K2: 親 ID 単位のロック

    def test_different_themes_of_one_parent_are_serialized(self):
        for env in self.each():
            env.scenario([env.dir.preflight(sleep=0.3), env.dir.reply(sleep=0.3)] * 2)
            results, errors = [], []

            def send(topic, env=env, results=results, errors=errors):
                try:
                    results.append(env.send(topic=topic))
                except BaseException as error:
                    errors.append(repr(error))
                    raise

            threads = [
                threading.Thread(target=send, args=(t,)) for t in ("theme-a", "theme-b")
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertEqual(
                sorted(code for code, _ in results), [0, 0], f"{results!r} {errors!r}"
            )
            rows = env.rows()
            starts = [r for r in rows if r["event"] == "start"]
            ends = [r for r in rows if r["event"] == "end"]
            self.assertEqual(len(starts), 4)
            for later, earlier_end in zip(starts[1:], ends[:-1]):
                self.assertGreaterEqual(later["time"], earlier_end["time"])
            self.assertEqual(len(env.topic_files()), 2)
            months = {p.relative_to(env.base).parts[:2] for p in env.topic_files()}
            self.assertEqual(len(months), 1)

    def test_busy_parent_lock_refuses_another_theme_without_sending(self):
        for env in self.each():
            env.scenario([env.dir.preflight(), env.dir.reply()])
            with history.parent_lock(env.base / ".locks" / "parent-1.lock", 1):
                code, result = env.send(topic="theme-b", lock_timeout="0.2")
                other_parent, _ = env.send(parent="parent-2", lock_timeout="0.2")
            self.assertEqual(code, 2)
            self.assertIs(result["sent"], False)
            self.assertIn("同じ親の別の送信が進行中", result["message"])
            self.assertEqual(other_parent, 0)
            self.assertEqual(len(env.calls()), 2)  # parent-2 の分だけ
            self.assertEqual(len(env.topic_files()), 1)

    # ---- K3・K6: 起動前の拒否

    def test_each_inconsistent_history_is_refused_with_its_own_reason(self):
        for env in self.each():
            self.check_inconsistent_histories(env)

    def check_inconsistent_histories(self, env):
        other = "claude" if env.caller == "codex" else "codex"
        env.scenario([env.dir.preflight(), env.dir.reply()])

        def two_months():
            self.put_state(env, "2026/01", topic="theme-y")
            self.put_state(env, "2026/02", topic="theme-z")

        def duplicate():
            self.put_state(env, "2026/01")
            self.put_state(env, "2026/01", dir_target=env.caller)

        cases = [
            (
                "caller 衝突",
                "別の親の種別",
                lambda: self.put_state(
                    env, "2026/01", caller_agent_type=common.AGENT_TYPES[other]
                ),
            ),
            (
                "別 topic の caller 衝突",
                "別の親の種別",
                lambda: self.put_state(
                    env,
                    "2026/01",
                    topic="theme-z",
                    caller_agent_type=common.AGENT_TYPES[other],
                ),
            ),
            ("複数月", "複数の月", two_months),
            ("同 topic 重複", "複数あります", duplicate),
            (
                "指定 target 不一致",
                "依頼先が、今回の指定と異なります",
                lambda: self.put_state(env, "2026/01", dir_target=env.caller),
            ),
            (
                "配置と state の target 不一致",
                "配置",
                lambda: self.put_state(
                    env,
                    "2026/01",
                    target_agent_type=common.AGENT_TYPES[env.caller],
                ),
            ),
            (
                "配置と state の topic 不一致",
                "配置",
                lambda: self.put_state(env, "2026/01", topic="theme-z", topic_key="x"),
            ),
            (
                "配置と state の親 ID 不一致",
                "配置",
                lambda: self.put_state(env, "2026/01", caller_session_id="parent-9"),
            ),
            (
                "別 topic の破損",
                "読めない",
                lambda: self.put_state(env, "2026/01", topic="theme-z").write_bytes(
                    b"broken"
                ),
            ),
            (
                "UTF-8 でない別 topic",
                "読めない",
                lambda: self.put_state(env, "2026/01", topic="theme-z").write_bytes(
                    b"\xff\xfe"
                ),
            ),
            (
                "同 topic の破損",
                "読めない",
                lambda: self.put_state(env, "2026/01").write_bytes(
                    b"---\nschema_version: 1\n---\n"
                ),
            ),
        ]
        reasons = set()
        for name, message, setup in cases:
            with self.subTest(case=name):
                shutil.rmtree(env.base, ignore_errors=True)
                setup()
                result = self.assert_refused_unsent(env, message, now=feb())
                reasons.add(result["message"])
        self.assertGreaterEqual(len(reasons), 6)

    def test_refused_history_is_not_rewritten_even_after_repeated_sends(self):
        for env in self.each():
            path = self.put_state(env, "2026/01")
            path.write_bytes(b"broken")
            env.scenario([env.dir.preflight(), env.dir.reply()])
            for _ in range(2):
                self.assertEqual(env.send()[0], 2)
            self.assertEqual(path.read_bytes(), b"broken")
            self.assertEqual(env.calls(), [])

    # ---- K6: 保存先・ロックの安全検査

    def test_lock_folder_linked_outside_is_refused_before_creating_anything(self):
        for caller in CALLERS:
            env = Env(self, caller)
            outside = env.stubs / "outside"
            outside.mkdir(exist_ok=True)
            env.base.mkdir(parents=True)
            if not link_dir(env.base / ".locks", outside):
                self.skipTest("リンクを作れない環境（OS の権限不足）のため未確認")
            env.scenario([env.dir.preflight(), env.dir.reply()])
            code, result = env.send()
            self.assertEqual(code, 2, result)
            self.assertIn("状態フォルダの外", result["message"])
            self.assertIs(result["sent"], False)
            self.assertEqual(list(outside.iterdir()), [])
            self.assertEqual(env.calls(), [])
            self.assertEqual(env.topic_files(), [])

    def test_state_base_linked_outside_is_refused(self):
        for caller in CALLERS:
            env = Env(self, caller)
            outside = env.stubs / "outside"
            outside.mkdir(exist_ok=True)
            if not link_dir(env.base, outside):
                self.skipTest("リンクを作れない環境（OS の権限不足）のため未確認")
            env.scenario([env.dir.preflight(), env.dir.reply()])
            code, result = env.send()
            self.assertEqual(code, 2, result)
            self.assertIn("状態フォルダの外", result["message"])
            self.assertEqual(list(outside.iterdir()), [])
            self.assertEqual(env.calls(), [])

    def test_candidate_folder_linked_outside_is_refused_before_reading(self):
        for caller in CALLERS:
            env = Env(self, caller)
            outside = env.stubs / "outside"
            outside.mkdir(exist_ok=True)
            seed = self.put_state(env, "2026/01", topic="theme-z")
            moved = outside / "theme-z.md"
            shutil.move(str(seed), str(moved))
            shutil.rmtree(seed.parent)
            if not link_dir(seed.parent, outside):
                self.skipTest("リンクを作れない環境（OS の権限不足）のため未確認")
            env.scenario([env.dir.preflight(), env.dir.reply()])
            with mock.patch.object(history, "parse_state", side_effect=AssertionError):
                code, result = env.send()
            self.assertEqual(code, 2, result)
            self.assertIn("状態フォルダの外", result["message"])
            self.assertEqual(env.calls(), [])
            self.assertTrue(moved.is_file())

    def test_git_tracked_lock_is_refused_and_no_lock_is_created(self):
        for env in self.each(real=True):
            lock = env.base / ".locks" / "parent-1.lock"
            lock.parent.mkdir(parents=True)
            lock.write_bytes(b"")
            added = subprocess.run(
                ["git", "-C", str(env.root), "add", "-f", "--", str(lock)],
                capture_output=True,
                check=False,
            )
            self.assertEqual(added.returncode, 0, added.stderr)
            env.scenario([env.dir.preflight(), env.dir.reply()])
            code, result = env.send()
            self.assertEqual(code, 2, result)
            self.assertIn("Git 管理外", result["message"])
            self.assertIs(result["sent"], False)
            self.assertEqual([p.name for p in lock.parent.iterdir()], ["parent-1.lock"])
            self.assertEqual(env.topic_files(), [])
            self.assertEqual(env.calls(), [])

    def test_not_ignored_storage_creates_no_lock(self):
        for env in self.each():
            env.write_gitignore(False)
            env.scenario([env.dir.preflight(), env.dir.reply()])
            code, result = env.send()
            self.assertEqual(code, 2)
            self.assertIn("Git 管理外", result["message"])
            self.assertFalse(env.base.exists())
            self.assertEqual(env.calls(), [])

    # ---- K4: 旧配置に触れない

    def test_old_layout_is_neither_read_nor_changed_and_its_ids_are_not_used(self):
        for env in self.each():
            old = env.base / env.caller / "2026" / "01" / "parent-1" / "theme-a.md"
            old.parent.mkdir(parents=True)
            old_data = {
                "schema_version": 1,
                "caller_agent_type": common.AGENT_TYPES[env.caller],
                "caller_session_id": "parent-1",
                "topic_key": "theme-a",
                "target_agent_type": common.AGENT_TYPES[env.dir.target],
                "target_session_id": "old-child",
                "target_session_log_path": None,
                "request_number": 3,
                "auto_replies_used": 0,
                "auto_replies_allowed": 2,
                "updated_at": "2026-01-01T00:00:00+00:00",
            }
            old.write_bytes(history.render_state(old_data, []).encode("utf-8"))
            old_lock = env.base / env.caller / ".locks" / "parent-1__theme-a.lock"
            old_lock.parent.mkdir(parents=True)
            old_lock.write_bytes(b"old lock")
            request = env.base / "requests" / "r.txt"
            request.parent.mkdir()
            request.write_bytes(b"request")
            tracked = [old, old_lock, request]
            before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in tracked}
            env.scenario(
                [env.dir.preflight(sid="new-child"), env.dir.reply(sid="new-child")]
            )
            code, result = env.send(now=feb())
            self.assertEqual(code, 0, result)
            self.assertEqual(
                {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in tracked}, before
            )
            self.assertEqual(len(env.calls()), 2)
            self.assertNotIn("old-child", json.dumps(env.calls()))
            fm, _ = env.state()
            self.assertEqual(fm["target_session_id"], "new-child")
            self.assertEqual(fm["request_number"], 1)
            self.assertEqual(env.state_path().parts[-5:-3], ("2026", "02"))
            old_files = [p for p in (env.base / env.caller).rglob("*") if p.is_file()]
            self.assertEqual(sorted(old_files), sorted([old, old_lock]))

    # ---- K7: 月の確定と保存失敗

    def test_failed_first_save_leaves_the_month_open_for_the_next_now(self):
        for env in self.each():
            env.scenario([env.dir.preflight(), env.dir.reply()])
            with mock.patch.object(
                history.os, "replace", side_effect=OSError("disk full")
            ) as replace:
                code, result = env.send(now=jan(31))
            self.assertEqual(code, 2, result)
            self.assertIs(result["sent"], False)
            self.assertEqual(replace.call_count, 1)
            _temp, final = replace.call_args.args
            self.assertEqual(Path(final).name, "theme-a.md")
            self.assertEqual(Path(final).parent.name, env.dir.target)
            self.assertEqual(Path(final).parts[-5:-3], ("2026", "01"))
            self.assertEqual(env.calls(), [])
            leftover = Path(final).parent
            self.assertEqual(list(leftover.iterdir()), [])  # 一時ファイルは消える
            tmp_file = leftover / ".theme-a.md.leftover.tmp"
            tmp_file.write_bytes(b"x")
            self.assertEqual(env.send(now=feb())[0], 0)
            self.assertEqual(env.state_path().parts[-5:-3], ("2026", "02"))
            self.assertTrue(tmp_file.is_file())
            self.assertEqual([p for p in leftover.iterdir() if p.suffix == ".md"], [])

    # ---- モック呼出しの順序・引数・回数

    def test_calls_to_git_lexists_write_replace_and_child_are_ordered(self):
        env = Env(self, "codex")
        (env.root / "notes").mkdir()
        (env.root / "notes" / "plan.md").write_text("x", encoding="utf-8")
        env.scenario([env.dir.preflight(), env.dir.reply()])
        real_lexists = os.path.lexists
        manager = mock.Mock()
        with (
            mock.patch.object(history, "_git", wraps=history._git) as git,
            mock.patch.object(claude.os.path, "lexists", wraps=real_lexists) as lexists,
            mock.patch.object(
                history, "_atomic_write", wraps=history._atomic_write
            ) as write,
            mock.patch.object(history.os, "replace", wraps=os.replace) as replace,
            mock.patch.object(service, "_run_child", wraps=service._run_child) as child,
        ):
            for name, mocked in (
                ("git", git),
                ("lexists", lexists),
                ("write", write),
                ("replace", replace),
                ("child", child),
            ):
                manager.attach_mock(mocked, name)
            code, result = env.send(
                now=jan(),
                extra=["--allow-edit", "許可", "--edit-path", "notes/plan.md"],
            )
        self.assertEqual(code, 0, result)
        deny = str(env.root / claude.EDIT_DENY_REL)
        labels = []
        for name, args, _kw in manager.mock_calls:
            if name == "git":
                labels.append(f"git:{args[1]}")
            elif name == "lexists":
                if str(args[0]) == deny:
                    labels.append("lexists:deny")
            elif name == "write":
                labels.append(f"write:{Path(args[0]).name}")
            elif name == "replace":
                labels.append("replace")
            elif name == "child":
                labels.append("child")
        self.assertEqual(
            labels,
            ["git:rev-parse", "lexists:deny", "git:check-ignore", "git:check-ignore"]
            + ["write:theme-a.md", "replace", "child", "write:theme-a.md", "replace"]
            + ["lexists:deny"]  # 本題の直前の再検証
            + ["write:theme-a.md", "replace", "child", "write:theme-a.md", "replace"],
        )
        lock = env.base / ".locks" / "parent-1.lock"
        state = env.base / "2026" / "01" / "parent-1" / "claude" / "theme-a.md"
        checks = [c for c in git.call_args_list if c.args[1] == "check-ignore"]
        self.assertEqual(
            [c.args for c in checks],
            [
                (env.root, "check-ignore", "-q", "--", str(lock)),
                (env.root, "check-ignore", "-q", "--", str(state)),
            ],
        )
        self.assertEqual(child.call_count, 2)
        self.assertEqual(write.call_count, 4)
        for call in write.call_args_list:
            self.assertEqual(call.args[0], state)
        for call in replace.call_args_list:
            self.assertEqual(Path(call.args[1]), state)
        pending = [common.MARK_PENDING in c.args[1] for c in write.call_args_list]
        self.assertEqual(pending, [True, False, True, False])


class TranscriptBackup(DirectionalCase):
    """子の正本生ログの最新1本のバックアップ（計画 K1〜K7、D1〜D3）。実ホームは探索せず、必ず一時フォルダで行う。"""

    NOTE = "生ログのバックアップ"

    def notes(self, result) -> str:
        return " ".join(result["notes"])

    def first(self, env, child="child-1", **kw):
        """正本を置き、プリフライトと本題まで成功させる。"""
        path = env.put_transcript(child, **kw)
        env.scenario([env.dir.preflight(sid=child), env.dir.reply(sid=child)])
        code, result = env.send()
        self.assertEqual(code, 0, result)
        return path, result

    def follow_up(self, env, scene=None, **kw):
        env.scenario([scene or env.dir.reply()])
        return env.send(text="続き", **kw)

    def kept(self, env, old: bytes, result, expected: str, topic="theme-a"):
        backup = env.backup_file(topic=topic)
        self.assertEqual(backup.read_bytes(), old)
        self.assertIn(self.NOTE, self.notes(result))
        self.assertIn(expected, self.notes(result))
        self.assertIn("旧バックアップは保持", self.notes(result))
        self.assertEqual(list(backup.parent.glob("*.tmp")), [])
        self.assertEqual(list(backup.parent.glob(".*.tmp")), [])

    # ---- D1: 保存と更新・分離・順序・ロック

    def test_preflight_and_main_turns_save_and_a_follow_up_replaces_the_backup(self):
        for env in self.each():
            path, result = self.first(env, count=3)
            self.assertIn("更新した（3 行）", self.notes(result))
            self.assertEqual(env.backup_file().read_bytes(), path.read_bytes())
            # 再開は同じファイルに追記される。後続は最新の内容で置き換える。
            with open(path, "ab") as stream:
                stream.write(
                    json.dumps({"sessionId": "child-1", "type": "event_msg"}).encode()
                    + b"\n"
                )
            code, result = self.follow_up(env)
            self.assertEqual(code, 0, result)
            self.assertEqual(env.backup_file().read_bytes(), path.read_bytes())
            self.assertEqual(env.backup_file().read_bytes().count(b"\n"), 4)
            self.assertEqual(
                sorted(p.name for p in env.backup_file().parent.parent.iterdir()),
                ["backups", "theme-a.md"],
            )

    def test_preflight_turn_alone_saves_even_when_the_main_turn_then_fails(self):
        for env in self.each():
            path = env.put_transcript("child-1")
            env.scenario([env.dir.preflight(), {**env.dir.reply(), "exit": 1}])
            code, _ = env.send()
            self.assertEqual(code, 3)
            self.assertEqual(env.backup_file().read_bytes(), path.read_bytes())

    def test_children_parents_and_themes_do_not_share_backups(self):
        for env in self.each():
            env.put_transcript("child-1", tag="one")
            env.put_transcript("child-2", tag="two")
            env.put_transcript("child-3", tag="three")
            env.scenario(
                [
                    env.dir.preflight(sid=f"child-{n}")
                    if kind == "pre"
                    else env.dir.reply(sid=f"child-{n}")
                    for n in (1, 2, 3)
                    for kind in ("pre", "main")
                ]
            )
            folders = set()
            for topic, parent, child, tag in (
                ("theme-a", "parent-1", "child-1", b"one"),
                ("theme-b", "parent-1", "child-2", b"two"),
                ("theme-a", "parent-2", "child-3", b"three"),
            ):
                self.assertEqual(env.send(topic=topic, parent=parent)[0], 0)
                folder = env.state_path(parent=parent, topic=topic).parent
                self.assertEqual(folder.name, env.dir.target)
                saved = folder / "backups" / f"{child}.jsonl"
                self.assertIn(tag, saved.read_bytes())
                folders.add(folder)
            # 同じ親・同じ依頼先のテーマは同じ backups を使い、子 ID のファイル名で分かれる。親が違えば別のフォルダ。
            self.assertEqual(len(folders), 2)
            names = {
                f.parent.name: sorted(p.name for p in (f / "backups").iterdir())
                for f in folders
            }
            self.assertEqual(
                names,
                {
                    "parent-1": ["child-1.jsonl", "child-2.jsonl"],
                    "parent-2": ["child-3.jsonl"],
                },
            )

    def test_backup_is_written_after_the_summary_is_saved_and_under_the_parent_lock(
        self,
    ):
        for env in self.each():
            env.put_transcript("child-1")
            lock = env.base / ".locks" / "parent-1.lock"
            events, held = [], []
            real = history._atomic_write_bytes

            def wrapper(path, data, real=real, events=events, held=held, lock=lock):
                kind = "jsonl" if str(path).endswith(".jsonl") else "md"
                if kind == "jsonl":
                    try:
                        with history.parent_lock(lock, 0.1):
                            held.append(False)
                    except common.Refused:
                        held.append(True)
                events.append(kind)
                return real(path, data)

            env.scenario([env.dir.preflight(), env.dir.reply()])
            with mock.patch.object(history, "_atomic_write_bytes", wrapper):
                code, result = env.send()
            self.assertEqual(code, 0, result)
            self.assertEqual(events, ["md", "md", "jsonl", "md", "md", "jsonl"])
            self.assertEqual(held, [True, True])

    def test_no_backup_when_the_summary_save_after_send_fails(self):
        for env in self.each():
            path = env.put_transcript("child-1")
            events = []
            real = history._atomic_write_bytes

            def wrapper(p, data, real=real, events=events):
                if str(p).endswith(".jsonl"):
                    events.append("jsonl")
                    return real(p, data)
                events.append("md")
                if events.count("md") == 4:  # 本題の送信後の保存
                    raise OSError("disk full")
                return real(p, data)

            env.scenario([env.dir.preflight(), env.dir.reply()])
            with mock.patch.object(history, "_atomic_write_bytes", wrapper):
                code, result = env.send()
            self.assertEqual(code, 4, result)
            self.assertEqual(result["status"], "save_failed")
            self.assertEqual(events.count("jsonl"), 1)  # プリフライトのターンだけ
            self.assertEqual(env.backup_file().read_bytes(), path.read_bytes())
            self.assertNotIn("更新した", self.notes(result))

    # ---- D2: 保存しない・旧版を保持する

    def test_unsafe_or_unclear_candidates_keep_the_old_backup(self):
        def other(env, path):
            path.write_bytes(env.transcript_lines("someone-else", 3))

        def remove(env, path):
            path.unlink()

        def not_utf8(env, path):
            path.write_bytes(env.transcript_lines("child-1", 3) + b"\xff\xfe\n")

        def duplicate(env, path):
            if env.dir.target == "codex":
                archived = env.codex_home / "archived_sessions"
                archived.mkdir(parents=True)
                (archived / path.name).write_bytes(path.read_bytes())
            else:
                env.put_transcript("child-1", name="proj-b")

        def other_forms_only(env, path):
            path.unlink()
            path.with_name(path.name + ".zst").write_bytes(b"x")
            path.with_name(path.stem + "_rollout-x.jsonl").write_bytes(b"x")

        cases = [
            ("別 ID", other, "別のセッション"),
            ("候補なし", remove, "見つからない"),
            ("UTF-8 以外", not_utf8, "UTF-8"),
            ("重複", duplicate, "重複"),
        ]
        for env in self.each():
            here = list(cases)
            if env.dir.target == "codex":
                here.append(("圧縮・revert のみ", other_forms_only, "対象外"))
            env.scenario([env.dir.preflight(), env.dir.reply()])
            path = env.put_transcript("child-1")
            self.assertEqual(env.send()[0], 0)
            old = env.backup_file().read_bytes()
            for name, mutate, expected in here:
                with self.subTest(env.caller, case=name):
                    mutate(env, path)
                    code, result = self.follow_up(env)
                    self.assertEqual(code, 0, result)
                    self.kept(env, old, result, expected)
                    # 次のケースのために、正本を元の状態へ戻す
                    shutil.rmtree(env.codex_home, ignore_errors=True)
                    shutil.rmtree(env.claude_home, ignore_errors=True)
                    env.put_transcript("child-1")

    def test_unreadable_oversized_and_changing_candidates_keep_the_old_backup(self):
        for env in self.each():
            path, _ = self.first(env)
            old = env.backup_file().read_bytes()
            real_open = os.open

            def deny(p, flags, *a, real_open=real_open, **k):
                if str(p).endswith(".jsonl"):
                    raise PermissionError(13, "denied")
                return real_open(p, flags, *a, **k)

            def grow(_path, path=path):
                with open(path, "ab") as stream:
                    stream.write(b'{"late": 1}\n')

            cases = [
                ("読取失敗", mock.patch.object(os, "open", deny), "読み取れなかった"),
                (
                    "サイズ上限",
                    mock.patch.object(transcripts, "MAX_TRANSCRIPT_BYTES", 10),
                    "上限",
                ),
                (
                    "書込み中",
                    mock.patch.object(transcripts, "_after_read", grow),
                    "書込み中",
                ),
            ]
            for name, patcher, expected in cases:
                with self.subTest(env.caller, case=name):
                    env.scenario([env.dir.reply()])
                    with patcher:
                        code, result = env.send(text="続き")
                    self.assertEqual(code, 0, result)
                    self.kept(env, old, result, expected)
                    self.assertNotIn(str(path.parent), self.notes(result))

    def test_incomplete_last_line_is_cut_and_the_complete_records_are_saved(self):
        for env in self.each():
            complete = env.transcript_lines("child-1", 3)
            path = env.put_transcript("child-1", data=complete + b'{"partial": "x')
            env.scenario([env.dir.preflight(), env.dir.reply()])
            code, result = env.send()
            self.assertEqual(code, 0, result)
            self.assertEqual(env.backup_file().read_bytes(), complete)
            self.assertIn("不完全な行は除いた", self.notes(result))
            self.assertIn(b"partial", path.read_bytes())  # 元は変えない
            # 完全な行がまだ無ければ保存せず、旧版を保持する
            path.write_bytes(b'{"sessionId": "child-1"')
            code, result = self.follow_up(env)
            self.assertEqual(code, 0)
            self.kept(env, complete, result, "完全な行がない")

    def test_save_failures_keep_the_old_backup_without_leaking_details(self):
        for env in self.each():
            self.first(env)
            old = env.backup_file().read_bytes()
            real_replace, real_mkstemp = os.replace, tempfile.mkstemp

            def replace(src, dst, real_replace=real_replace):
                if str(dst).endswith(".jsonl"):
                    raise OSError("secret-detail")
                return real_replace(src, dst)

            def mkstemp(*a, real_mkstemp=real_mkstemp, **k):
                if Path(k.get("dir", "")).name == "backups":
                    raise OSError("secret-detail")
                return real_mkstemp(*a, **k)

            for name, patcher in (
                ("原子置換", mock.patch.object(history.os, "replace", replace)),
                ("書込み", mock.patch.object(history.tempfile, "mkstemp", mkstemp)),
            ):
                with self.subTest(env.caller, case=name):
                    env.scenario([env.dir.reply()])
                    with patcher:
                        code, result = env.send(text="続き")
                    self.assertEqual(code, 0, result)
                    self.kept(env, old, result, "保存に失敗した")
                    self.assertNotIn("secret", self.notes(result))

    def test_unexpected_exceptions_do_not_change_the_send_result(self):
        for env in self.each():
            self.first(env)
            old = env.backup_file().read_bytes()
            boom = mock.Mock(side_effect=RuntimeError("secret-detail"))
            for name, patcher in (
                ("保存", mock.patch.object(service, "save_backup", boom)),
                (
                    "探索",
                    mock.patch.object(
                        service, "_find_transcript", mock.Mock(side_effect=ValueError)
                    ),
                ),
                (
                    "ID 検査",
                    mock.patch.object(
                        service, "check_child_id", mock.Mock(side_effect=KeyError)
                    ),
                ),
            ):
                with self.subTest(env.caller, case=name):
                    before = len(env.calls())
                    env.scenario([env.dir.reply(text="回答")])
                    with patcher:
                        code, result = env.send(text="続き")
                    self.assertEqual(code, 0, result)
                    self.assertIs(result["ok"], True)
                    self.assertEqual(result["status"], "ok")
                    self.assertEqual(result["answer"], "回答")
                    self.assertEqual(len(env.calls()) - before, 1)
                    self.kept(env, old, result, "想定外のエラー")
                    self.assertNotIn("secret", self.notes(result))
            self.assertNotIn(common.MARK_PENDING, env.state()[1])

    def test_invalid_child_ids_are_not_used_as_paths(self):
        for env in self.each():
            for index, child in enumerate(("CON", "nul", "a.b", "x" * 129, "a b")):
                with self.subTest(env.caller, child=child):
                    topic = f"theme-{index}"
                    env.scenario(
                        [env.dir.preflight(sid=child), env.dir.reply(sid=child)]
                    )
                    code, result = env.send(topic=topic)
                    self.assertEqual(code, 0, result)
                    self.assertIn("形式ではない", self.notes(result))
                    folder = env.state_path(topic=topic).parent
                    self.assertFalse((folder / "backups").exists())

    def test_unconfirmed_mismatched_and_failed_turns_never_save(self):
        for env in self.each():
            path, _ = self.first(env)
            old = env.backup_file().read_bytes()
            with open(path, "ab") as stream:
                stream.write(b'{"sessionId": "child-1", "late": 1}\n')
            scenes = [("不一致", env.dir.reply(sid="other-id"), "確認できていない")]
            if env.dir.target == "codex":
                scenes.append(
                    ("未確認", env.dir.reply(thread=False), "確認できていない")
                )
            scenes += [
                (name, scene, "成功していない") for name, scene in env.dir.bad_outputs()
            ]
            for name, scene, expected in scenes:
                with self.subTest(env.caller, case=name):
                    env.scenario([scene])
                    code, result = env.send(text="続き", extra=["--ack-unconfirmed-id"])
                    self.assertIn(code, (0, 3), result)
                    self.assertEqual(env.backup_file().read_bytes(), old)
                    self.assertIn(expected, self.notes(result))
                    # 次のケースが拒否されないよう、停止の印を成功へ戻す
                    state = env.state_path()
                    text = state.read_bytes().decode("utf-8")
                    for mark in (
                        common.MARK_MISMATCH,
                        common.MARK_HALT,
                        common.MARK_UNCONFIRMED,
                    ):
                        text = text.replace(mark, "成功")
                    state.write_bytes(text.encode("utf-8"))

    def test_failed_preflight_never_saves(self):
        for env in self.each():
            env.put_transcript("child-1")
            env.scenario([env.dir.preflight(answer_id="other")])
            code, result = env.send()
            self.assertEqual(code, 3)
            self.assertIn("成功していない", self.notes(result))
            self.assertFalse((env.state_path().parent / "backups").exists())

    def test_claimed_log_path_must_match_the_candidate_found_by_id(self):
        for env in self.each():
            path = env.put_transcript("child-1")
            decoy = env.tmp_root / "decoy.jsonl"
            decoy.write_bytes(b"{}\n")
            # 申告が候補と一致すれば補助として受け入れる
            env.scenario([env.dir.preflight(log=str(path)), env.dir.reply()])
            code, result = env.send(topic="theme-ok")
            self.assertEqual(code, 0, result)
            self.assertIn("更新した", self.notes(result))
            self.assertEqual(
                env.backup_file(topic="theme-ok").read_bytes(), path.read_bytes()
            )
            # 別の実在ファイルを申告した（偽パス）場合は保存しない
            env.put_transcript("child-2")
            env.scenario(
                [
                    env.dir.preflight(sid="child-2", log=str(decoy)),
                    env.dir.reply(sid="child-2"),
                ]
            )
            code, result = env.send(topic="theme-bad")
            self.assertEqual(code, 0, result)
            self.assertIn("申告されたログパス", self.notes(result))
            self.assertFalse(env.backup_file("child-2", topic="theme-bad").exists())
            self.assertNotIn(str(decoy), self.notes(result))
            # 存在しない申告は保存されず、ID による探索だけで保存される
            missing = env.tmp_root / "none.jsonl"
            env.put_transcript("child-3")
            env.scenario(
                [
                    env.dir.preflight(sid="child-3", log=str(missing)),
                    env.dir.reply(sid="child-3"),
                ]
            )
            code, result = env.send(topic="theme-none")
            self.assertEqual(code, 0, result)
            self.assertIn("更新した", self.notes(result))
            self.assertTrue(env.backup_file("child-3", topic="theme-none").exists())

    def test_a_claimed_path_that_disagrees_keeps_the_old_backup(self):
        for env in self.each():
            self.first(env)
            old = env.backup_file().read_bytes()
            decoy = env.tmp_root / "decoy.jsonl"
            decoy.write_bytes(b"{}\n")
            state = env.state_path()
            text = state.read_bytes().decode("utf-8")
            state.write_bytes(
                text.replace(
                    "target_session_log_path: null",
                    "target_session_log_path: " + json.dumps(str(decoy)),
                ).encode("utf-8")
            )
            code, result = self.follow_up(env)
            self.assertEqual(code, 0, result)
            self.kept(env, old, result, "申告されたログパス")

    def test_concurrent_sends_keep_each_childs_backup(self):
        for env in self.each():
            for child in ("child-1", "child-2"):
                env.put_transcript(child, tag=child)
            env.scenario(
                [
                    env.dir.preflight(sid="child-1", sleep=0.2),
                    env.dir.reply(sid="child-1", sleep=0.2),
                    env.dir.preflight(sid="child-2"),
                    env.dir.reply(sid="child-2"),
                ]
            )
            results, errors = [], []

            def send(topic, env=env, results=results, errors=errors):
                try:
                    results.append(env.send(topic=topic))
                except BaseException as error:
                    errors.append(repr(error))
                    raise

            threads = [
                threading.Thread(target=send, args=(t,)) for t in ("theme-a", "theme-b")
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertEqual(
                sorted(code for code, _ in results), [0, 0], f"{results!r} {errors!r}"
            )
            for topic in ("theme-a", "theme-b"):
                child = env.state(topic=topic)[0]["target_session_id"]
                backup = env.backup_file(child, topic=topic)
                self.assertIn(child.encode(), backup.read_bytes())
                self.assertEqual(
                    backup.read_bytes(), env.transcript_file(child).read_bytes()
                )
                self.assertEqual(
                    sorted(p.name for p in backup.parent.iterdir()),
                    ["child-1.jsonl", "child-2.jsonl"],
                )

    # ---- 探索の規則（K6・K7）

    def require_dir_links(self):
        """フォルダのリンク（symlink か junction）を作れなければ、成功と数えず skip する（ループの外で呼ぶ）。"""
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "target").mkdir()
            if not link_dir(Path(tmp) / "link", Path(tmp) / "target"):
                self.skipTest("symlink も junction も作れない環境のため未確認")

    def link_case(self, env, make_link):
        path = env.put_transcript("child-1")
        env.scenario([env.dir.preflight(), env.dir.reply()])
        self.assertEqual(env.send()[0], 0)
        old = env.backup_file().read_bytes()
        outside = env.tmp_root / "outside"
        outside.mkdir()
        self.assertTrue(make_link(path, outside), "事前に確認したリンクを作れなかった")
        code, result = self.follow_up(env)
        self.assertEqual(code, 0, result)
        self.kept(env, old, result, "リンク")

    def test_linked_folders_are_not_followed(self):
        self.require_dir_links()
        for env in self.each():

            def make(path, outside, env=env):
                point = path.parent if env.dir.target == "claude" else path.parents[2]
                moved = outside / "moved"
                shutil.move(str(point), str(moved))
                return link_dir(point, moved)

            self.link_case(env, make)

    def test_linked_trust_region_is_not_followed(self):
        self.require_dir_links()
        for env in self.each():

            def make(path, outside, env=env):
                if env.dir.target == "claude":
                    point = env.claude_home / "projects"
                else:
                    point = env.codex_home / "sessions"
                moved = outside / "moved"
                shutil.move(str(point), str(moved))
                return link_dir(point, moved)

            self.link_case(env, make)

    def test_linked_file_is_not_followed(self):
        with tempfile.TemporaryDirectory() as tmp:
            try:
                os.symlink(Path(tmp) / "a", Path(tmp) / "b")
            except (OSError, NotImplementedError):
                self.skipTest("ファイルの symlink を作れない環境のため未確認")
        for env in self.each():

            def make(path, outside):
                moved = outside / path.name
                shutil.move(str(path), str(moved))
                try:
                    os.symlink(moved, path)
                except (OSError, NotImplementedError):
                    return False
                return True

            self.link_case(env, make)

    def test_a_candidate_reported_as_a_link_is_excluded(self):
        """ファイルの symlink を作れない環境でも、リンク判定の結果が除外に使われることを確かめる。"""
        for env in self.each():
            self.first(env)
            old = env.backup_file().read_bytes()

            def flag(path):
                return str(path).endswith(".jsonl")

            module = claude if env.dir.target == "claude" else codex
            name = "_is_link" if env.dir.target == "claude" else "is_link"
            with mock.patch.object(module, name, flag):
                code, result = self.follow_up(env)
            self.assertEqual(code, 0, result)
            self.kept(env, old, result, "リンク")

    def test_roots_come_from_the_environment_or_the_temporary_home_only(self):
        for env in self.each():
            self.assertEqual(codex._transcript_root(), env.codex_home)
            self.assertEqual(claude._transcript_root(), env.claude_home)
            with mock.patch.dict(os.environ):
                os.environ.pop("CODEX_HOME")
                os.environ.pop("CLAUDE_CONFIG_DIR")
                self.assertEqual(codex._transcript_root(), env.home / ".codex")
                self.assertEqual(claude._transcript_root(), env.home / ".claude")
                # 環境変数が未設定でも、探すのは一時ホームの中だけ。
                if env.dir.target == "claude":
                    env.claude_home = env.home / ".claude"
                else:
                    env.codex_home = env.home / ".codex"
                path = env.put_transcript("child-1")
                env.scenario([env.dir.preflight(), env.dir.reply()])
                code, result = env.send()
                self.assertEqual(code, 0, result)
                self.assertEqual(env.backup_file().read_bytes(), path.read_bytes())
            self.assertTrue(env.searched_roots)
            for root in env.searched_roots:
                self.assertTrue(root.is_relative_to(env.tmp_root), root)

    def test_missing_root_means_not_saved_without_looking_elsewhere(self):
        for env in self.each():
            env.scenario([env.dir.preflight(), env.dir.reply()])
            code, result = env.send()
            self.assertEqual(code, 0, result)
            self.assertIn("見つからない", self.notes(result))
            self.assertFalse((env.state_path().parent / "backups").exists())

    def test_codex_file_names_are_matched_exactly(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "sessions" / "2026" / "12" / "02"
            folder.mkdir(parents=True)

            def meta(value):
                row = {"type": "session_meta", "payload": {"id": value}}
                return (json.dumps(row) + "\n").encode()

            (folder / "rollout-t-def_rid.jsonl").write_bytes(meta("def"))
            (folder / "rollout-t-def.jsonl.zst").write_bytes(b"x")
            with self.assertRaises(transcripts.TranscriptUnavailable) as caught:
                codex._find_transcript(root, "def")
            self.assertIn("対象外", caught.exception.reason)
            # 長い別 ID の末尾が一致しても、内容の ID で別セッションとして除外する
            (folder / "rollout-t-abc-def.jsonl").write_bytes(meta("abc-def"))
            with self.assertRaises(transcripts.TranscriptUnavailable) as caught:
                codex._find_transcript(root, "def")
            self.assertIn("別のセッション", caught.exception.reason)
            (folder / "rollout-t-def.jsonl").write_bytes(meta("def"))
            with self.assertRaises(transcripts.TranscriptUnavailable) as caught:
                codex._find_transcript(root, "def")  # 末尾一致の2件は重複
            self.assertIn("重複", caught.exception.reason)

    def test_claude_identity_uses_the_first_record_with_a_session_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "projects" / "p"
            folder.mkdir(parents=True)
            rows = [{"type": "summary"}, {"sessionId": "abc"}, {"sessionId": "zzz"}]

            def write():
                body = "".join(json.dumps(r) + "\n" for r in rows)
                (folder / "abc.jsonl").write_bytes(body.encode())

            write()
            self.assertEqual(claude._find_transcript(root, "abc").lines, 3)
            rows[1]["sessionId"] = "other"
            write()
            with self.assertRaises(transcripts.TranscriptUnavailable) as caught:
                claude._find_transcript(root, "abc")
            self.assertIn("別のセッション", caught.exception.reason)

    def test_helpers_reject_outside_paths_and_bad_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            region = Path(tmp) / "projects"
            region.mkdir()
            outside = Path(tmp) / "elsewhere.jsonl"
            outside.write_bytes(b"{}\n")
            with self.assertRaises(transcripts.TranscriptUnavailable) as caught:
                transcripts.ensure_inside(region, outside)
            self.assertIn("信頼領域の外", caught.exception.reason)
            transcripts.ensure_inside(region, region / "a.jsonl")
        for good in ("a", "A-1", "0" * 128, "11111111-2222-3333-4444-555555555555"):
            self.assertEqual(transcripts.check_child_id(good), good)
        for bad in (
            "",
            "x" * 129,
            "a_b",
            "a.b",
            "日本語",
            "a\n",
            None,
            1,
            "COM1",
            "lpt9",
        ):
            with self.assertRaises(transcripts.TranscriptUnavailable, msg=repr(bad)):
                transcripts.check_child_id(bad)
        self.assertEqual(transcripts.complete_records(b"a\nb\nc"), (b"a\nb\n", True))
        self.assertEqual(transcripts.complete_records(b"a\n"), (b"a\n", False))
        self.assertEqual(transcripts.complete_records(b"abc"), (b"", True))

    # ---- D3: 既存の探索・拒否への非干渉

    def test_backups_folder_does_not_change_the_scan_or_refusals(self):
        for env in self.each():
            self.first(env)
            folder = env.state_path().parent

            def scan(env=env):
                return history.scan_parent(
                    env.base, env.caller, "parent-1", "theme-a", env.dir.target
                )

            before = scan()
            (folder / "backups" / "stray.md").write_text(
                "履歴ではない", encoding="utf-8"
            )
            (folder / "backups" / "nested").mkdir()
            after = scan()
            self.assertEqual(
                (after.month, after.existing), (before.month, before.existing)
            )
            self.assertEqual(after.existing, env.state_path())
            self.assertEqual(self.follow_up(env)[0], 0)
            # 別テーマの新規は、backups があっても探索で拒否されない
            env.scenario(
                [env.dir.preflight(sid="child-2"), env.dir.reply(sid="child-2")]
            )
            self.assertEqual(env.send(topic="theme-b")[0], 0)
            self.assertEqual(
                sorted(p.name for p in folder.iterdir()),
                ["backups", "theme-a.md", "theme-b.md"],
            )
            # 不整合な履歴の拒否も従来どおり
            state = env.state_path()
            state.write_bytes(
                state.read_bytes()
                .decode("utf-8")
                .replace("caller_session_id: parent-1", "caller_session_id: parent-9")
                .encode("utf-8")
            )
            code, result = env.send(text="さらに")
            self.assertEqual(code, 2)
            self.assertIs(result["sent"], False)


class AntigravityDispatchTests(unittest.TestCase):
    """Antigravity アダプタと 3 環境双方向の統合テスト。"""

    def history_argv(self, text: str) -> list[list[str]]:
        prefix = "- 実行引数: "
        lines = [
            line[len(prefix) :] for line in text.splitlines() if line.startswith(prefix)
        ]
        return [json.loads(line) for line in lines]

    def test_three_way_detect_bidirectional_and_refusals(self):
        # 既定互換: codex -> claude, claude -> codex
        for caller, default_target in (("codex", "claude"), ("claude", "codex")):
            with contextlib.closing(Env(self, caller)) as env:
                code, result = dispatch.run(["detect", "--caller", caller], cwd=env.root)
                self.assertEqual(code, 0, result)
                self.assertEqual(result["target"], default_target)
                self.assertEqual(result["targets"][0]["id"], "fixture-id")

        # antigravity 親で --target 省略は拒否
        with contextlib.closing(Env(self, "antigravity", target="codex")) as env:
            code, result = dispatch.run(["detect", "--caller", "antigravity"], cwd=env.root)
            self.assertEqual(code, 2, result)
            self.assertEqual(result["status"], "refused")

        # 同種拒否 (3環境すべて)
        for kind in ("codex", "claude", "antigravity"):
            other = "codex" if kind != "codex" else "claude"
            with contextlib.closing(Env(self, kind, target=other)) as env:
                code, result = dispatch.run(
                    ["detect", "--caller", kind, "--target", kind], cwd=env.root
                )
                self.assertEqual(code, 2, (kind, result))
                self.assertEqual(result["status"], "refused")

        # 異種 --target 指定で全組み合わせ許可
        pairs = (
            ("codex", "antigravity"),
            ("claude", "antigravity"),
            ("antigravity", "codex"),
            ("antigravity", "claude"),
            ("codex", "claude"),
            ("claude", "codex"),
        )
        for caller, target in pairs:
            with self.subTest(caller=caller, target=target), contextlib.closing(
                Env(self, caller, target=target)
            ) as env:
                code, result = dispatch.run(
                    ["detect", "--caller", caller, "--target", target], cwd=env.root
                )
                self.assertEqual(code, 0, result)
                self.assertEqual(result["target"], target)
                self.assertEqual(result["targets"][0]["id"], "fixture-id")

    def test_three_way_send_bidirectional_and_refusals(self):
        # antigravity 親で --target 省略は起動前に拒否
        with contextlib.closing(Env(self, "antigravity", target="codex")) as env:
            env._explicit_target = None
            env.scenario([env.dir.preflight(), env.dir.reply()])
            code, result = env.send()
            self.assertEqual(code, 2, result)
            self.assertIs(result["sent"], False)
            self.assertEqual(env.calls(), [])

        # antigravity -> antigravity 同種拒否
        with contextlib.closing(Env(self, "antigravity", target="antigravity")) as env:
            env.scenario([env.dir.preflight(), env.dir.reply()])
            code, result = env.send()
            self.assertEqual(code, 2, result)
            self.assertIs(result["sent"], False)
            self.assertEqual(env.calls(), [])

        # 3 環境双方向のプリフライト・本題・後続成功
        pairs = (
            ("codex", "antigravity"),
            ("claude", "antigravity"),
            ("antigravity", "codex"),
            ("antigravity", "claude"),
        )
        for caller, target in pairs:
            with self.subTest(caller=caller, target=target), contextlib.closing(
                Env(self, caller, target=target)
            ) as env:
                env.scenario(
                    [
                        env.dir.preflight(sid="child-1"),
                        env.dir.reply(sid="child-1", text="本題回答"),
                        env.dir.reply(sid="child-1", text="後続回答"),
                    ]
                )
                code, result = env.send()
                self.assertEqual(code, 0, result)
                self.assertEqual(result["answer"], "本題回答")
                fm, _ = env.state()
                self.assertEqual(fm["caller_agent_type"], common.AGENT_TYPES[caller])
                self.assertEqual(fm["target_agent_type"], common.AGENT_TYPES[target])
                self.assertEqual(fm["target_session_id"], "child-1")
                code, result = env.send(text="続き")
                self.assertEqual(code, 0, result)
                self.assertEqual(result["answer"], "後続回答")
                self.assertEqual(len(env.calls()), 3)

    def test_parent_id_from_env_for_antigravity(self):
        env = Env(self, "antigravity", target="codex")
        env.scenario([env.dir.preflight(), env.dir.reply()])
        with mock.patch.dict(
            os.environ, {"ANTIGRAVITY_CONVERSATION_ID": "agy-parent-42"}
        ):
            code, result = env.send(parent=None)
            self.assertEqual(code, 2, result)
            self.assertEqual(env.calls(), [])
            code, result = env.send(parent=None, extra=["--parent-id-from-env"])
            self.assertEqual(code, 0, result)
            self.assertTrue(env.state_path(parent="agy-parent-42").exists())
            code, _ = env.send(
                parent="p-1", extra=["--parent-id-from-env"], topic="theme-b"
            )
            self.assertEqual(code, 2)
        with mock.patch.dict(os.environ, clear=False):
            os.environ.pop("ANTIGRAVITY_CONVERSATION_ID", None)
            code, result = env.send(
                parent=None, extra=["--parent-id-from-env"], topic="theme-c"
            )
            self.assertEqual(code, 2, result)

    def test_antigravity_argv_ndjson_stdin_settings_and_history_redaction(self):
        env = Env(self, "codex", real=True, target="antigravity")
        env.scenario(
            [
                env.dir.preflight(sid="agy-1"),
                env.dir.reply(sid="agy-1", text="了解しました。"),
                env.dir.reply(sid="agy-1", text="再開回答。"),
            ]
        )
        code, result = env.send(text=REQUEST + "- 例: 日本語と絵文字🙂\n")
        self.assertEqual(code, 0, result)
        code, result = env.send(text="続きの質問")
        self.assertEqual(code, 0, result)

        preflight, main, follow = env.calls()
        expected_settings = {
            "agentMode": "",
            "toolPermission": "request-review",
            "permissions": {"deny": ["write_file(*)", "command(*)"]},
        }
        for index, call in enumerate((preflight, main, follow)):
            argv = call["argv"]
            self.assertEqual(
                argv[:5],
                ["--input-format", "stream-json", "--output-format", "stream-json", "--settings"],
            )
            self.assertEqual(call.get("settings_content"), expected_settings)
            settings_path = Path(call["settings_path"])
            self.assertFalse(settings_path.exists())
            self.assertFalse(settings_path.parent.exists())
            if index == 0:
                self.assertIn("--mode", argv)
                self.assertEqual(argv[argv.index("--mode") + 1], "plan")
                self.assertNotIn("--resume", argv)
            else:
                self.assertNotIn("--mode", argv)
                self.assertEqual(argv[argv.index("--resume") + 1], "agy-1")
            # stdin は UTF-8 NDJSON 1 行
            raw_stdin = call["stdin"]
            self.assertTrue(raw_stdin.endswith("\n"))
            self.assertEqual(len(raw_stdin.splitlines()), 1)
            msg = json.loads(raw_stdin)
            self.assertEqual(msg["event"], "user")
            self.assertIsInstance(msg["message"]["content"], str)

        main_msg = json.loads(main["stdin"])
        self.assertIn("日本語と絵文字🙂", main_msg["message"]["content"])

        _, state_text = env.state()
        self.assertIn("日本語と絵文字🙂", state_text)
        self.assertNotIn(str(env.exe), state_text)
        self.assertNotIn(str(env.stubs), state_text)
        for call in (preflight, main, follow):
            self.assertNotIn(call["settings_path"], state_text)
        shown_argvs = self.history_argv(state_text)
        self.assertEqual(len(shown_argvs), 3)
        for shown in shown_argvs:
            self.assertEqual(shown[0], "agy")
            self.assertEqual(shown[shown.index("--settings") + 1], "<settings-file>")

    def test_antigravity_workspace_edit_allowance_and_refusals(self):
        deny_all = {
            "agentMode": "",
            "toolPermission": "request-review",
            "permissions": {"deny": ["write_file(*)", "command(*)"]},
        }
        deny_command_only = {
            "agentMode": "",
            "toolPermission": "request-review",
            "permissions": {"deny": ["command(*)"]},
        }
        for caller in ("codex", "claude"):
            with contextlib.closing(Env(self, caller, target="antigravity")) as env:
                (env.root / "notes.md").write_text("x", encoding="utf-8")
                env.scenario([env.dir.preflight(), env.dir.reply()])
                # 1. --edit-path・空の --allow-edit・新規 --kind auto + --allow-edit は送信前拒否
                for kind, extra in (
                    ("request", ["--edit-path", "notes.md"]),
                    ("request", ["--allow-edit", "編集してよい", "--edit-path", "notes.md"]),
                    ("request", ["--allow-edit", ""]),
                    ("request", ["--allow-edit", "   "]),
                    ("auto", ["--allow-edit", "編集してよい"]),
                ):
                    with self.subTest(caller=caller, kind=kind, extra=extra):
                        code, result = env.send(kind=kind, extra=extra)
                        self.assertEqual(code, 2, result)
                        self.assertEqual(result["status"], "refused")
                        self.assertIs(result["sent"], False)
                        self.assertEqual(env.calls(), [])
                        self.assertEqual(env.topic_files(), [])

                # 2. 手動 --kind request で --allow-edit 指定時のみワークスペース編集許可（重複時は最後を採用）
                permission = "最後の許可原文"
                env.scenario(
                    [
                        env.dir.preflight(sid="agy-edit"),
                        env.dir.reply(sid="agy-edit", text="初回編集回答"),
                        env.dir.reply(sid="agy-edit", text="許可なし手動回答"),
                        env.dir.reply(sid="agy-edit", text="自動回答"),
                        env.dir.reply(sid="agy-edit", text="後続編集回答"),
                    ]
                )
                code, result = env.send(
                    extra=["--allow-edit", "最初の原文", "--allow-edit", permission]
                )
                self.assertEqual(code, 0, result)
                preflight_call, main_call = env.calls()
                self.assertEqual(preflight_call.get("settings_content"), deny_all)
                self.assertEqual(main_call.get("settings_content"), deny_command_only)
                _, state_text = env.state()
                self.assertIn(
                    f"- 権限指定: --settings <settings-file>（workspace-write (deny command)）（ユーザー許可の原文: {permission}）",
                    state_text,
                )
                self.assertNotIn("最初の原文", state_text)

                # 3. 次回の許可なし再開（手動・自動）では再び read-only（非継承）
                code, result = env.send(text="次の確認")
                self.assertEqual(code, 0, result)
                self.assertEqual(env.calls()[2].get("settings_content"), deny_all)
                code, result = env.send(kind="auto", text="自動返信")
                self.assertEqual(code, 0, result)
                self.assertEqual(env.calls()[3].get("settings_content"), deny_all)
                _, state_text = env.state()
                self.assertIn(
                    "- 権限指定: --settings <settings-file>（read-only）",
                    state_text,
                )

                # 4. 既存テーマへの --kind auto + --allow-edit は送信前拒否
                before = len(env.calls())
                code, result = env.send(
                    kind="auto", text="自動編集試行", extra=["--allow-edit", "許可"]
                )
                self.assertEqual(code, 2, result)
                self.assertEqual(result["status"], "refused")
                self.assertIs(result["sent"], False)
                self.assertEqual(len(env.calls()), before)

                # 5. 既存テーマへの手動 --kind request + --allow-edit は当該ターンのみ再び許可
                code, result = env.send(
                    text="手動後続の編集", extra=["--allow-edit", "後続も編集してよい"]
                )
                self.assertEqual(code, 0, result)
                self.assertEqual(env.calls()[4].get("settings_content"), deny_command_only)
                self.assertIn(
                    "（ユーザー許可の原文: 後続も編集してよい）",
                    env.state()[1],
                )

    def test_antigravity_evaluate_errors_mismatch_usage_and_stderr(self):
        env = Env(self, "codex", target="antigravity")
        # プリフライト失敗時は本題未送信
        for index, (name, scene) in enumerate(env.dir.bad_outputs()):
            with self.subTest(case=name):
                env.scenario([scene, env.dir.reply()])
                before = len(env.calls())
                code, result = env.send(topic=f"theme-{index}")
                self.assertEqual(code, 3, result)
                self.assertEqual(len(env.calls()) - before, 1)

        # 再開時 ID 不一致で MARK_MISMATCH 停止
        env.scenario(
            [
                env.dir.preflight(sid="agy-1"),
                env.dir.reply(sid="agy-1"),
                env.dir.reply(sid="agy-other"),
            ]
        )
        self.assertEqual(env.send(topic="mismatch-topic")[0], 0)
        code, result = env.send(topic="mismatch-topic", text="続き")
        self.assertEqual(code, 3, result)
        self.assertTrue(env.last_result(topic="mismatch-topic").startswith(common.MARK_MISMATCH))
        self.assertEqual(env.send(topic="mismatch-topic", kind="auto", text="a")[0], 2)
        self.assertEqual(env.send(topic="mismatch-topic", text="b")[0], 2)

        # init と result の conversation_id 不一致
        mismatch_init = antigravity._evaluate(
            process.ChildResult(
                0,
                (
                    json.dumps({"event": "init", "conversation_id": "id-1"})
                    + "\n"
                    + json.dumps(
                        {
                            "event": "result",
                            "result": {
                                "conversation_id": "id-2",
                                "status": "SUCCESS",
                                "response": "ok",
                            },
                        }
                    )
                    + "\n"
                ).encode("utf-8"),
                b"",
            ),
            env.stubs / "unused.txt",
            True,
            None,
        )
        self.assertFalse(mismatch_init.ok)
        self.assertIn("一致しない", mismatch_init.reason)

        # 非ゼロ終了 + result.error + stderr_tail
        err_outcome = antigravity._evaluate(
            process.ChildResult(
                1,
                (
                    json.dumps(
                        {
                            "event": "result",
                            "result": {
                                "conversation_id": "agy-1",
                                "status": "ERROR",
                                "error": {"message": "permission denied"},
                            },
                        }
                    )
                    + "\n"
                ).encode("utf-8"),
                b"stderr detail line",
            ),
            env.stubs / "unused.txt",
            False,
            "agy-1",
        )
        self.assertFalse(err_outcome.ok)
        self.assertIn("permission denied", err_outcome.reason)
        self.assertEqual(err_outcome.stderr_tail, "stderr detail line")

        # usage ノートは本題以降のみ
        usage = {"input_tokens": 12, "output_tokens": 34}
        env.scenario(
            [
                env.dir.patch(env.dir.preflight(sid="agy-u"), usage=usage),
                env.dir.patch(env.dir.reply(sid="agy-u"), usage=usage),
            ]
        )
        code, result = env.send(topic="usage-topic")
        self.assertEqual(code, 0, result)
        usage_notes = [n for n in result["notes"] if n.startswith("使用量: ")]
        self.assertEqual(len(usage_notes), 1)
        self.assertIn("input_tokens=12", usage_notes[0])
        self.assertIn("output_tokens=34", usage_notes[0])

    def test_antigravity_transcript_root_lookup_and_backup(self):
        env = Env(self, "codex", target="antigravity")
        self.assertEqual(
            antigravity._transcript_root(),
            env.home / ".gemini" / "antigravity-cli" / "brain",
        )
        path = env.put_transcript("agy-1", count=3)
        env.scenario([env.dir.preflight(sid="agy-1"), env.dir.reply(sid="agy-1")])
        code, result = env.send()
        self.assertEqual(code, 0, result)
        self.assertIn("更新した（3 行）", " ".join(result["notes"]))
        self.assertEqual(env.backup_file("agy-1").read_bytes(), path.read_bytes())

        # 先頭 500 行以内に無く 501 行目以降にだけ child_id がある場合は未取得
        lines = [json.dumps({"type": "EVENT", "n": i}) for i in range(500)]
        lines.append(
            json.dumps({"type": "PLANNER_RESPONSE", "conversationId": "agy-1"})
        )
        path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
        env.scenario([env.dir.reply(sid="agy-1")])
        code, result = env.send(text="続き")
        self.assertEqual(code, 0, result)
        self.assertIn("確認できない", " ".join(result["notes"]))
        # 旧バックアップは保持
        self.assertEqual(env.backup_file("agy-1").read_bytes().count(b"\n"), 3)

        # 別 ID のみ書かれている場合
        path.write_bytes(env.transcript_lines("someone-else", 3))
        env.scenario([env.dir.reply(sid="agy-1")])
        code, result = env.send(text="さらに")
        self.assertEqual(code, 0, result)
        self.assertIn("別のセッション", " ".join(result["notes"]))

        # リンク判定された場合は除外（ファイル・途中フォルダ）
        env.put_transcript("agy-1", count=2)
        for target_suffix in (".jsonl", ".system_generated"):
            with self.subTest(link_suffix=target_suffix):
                with mock.patch.object(
                    antigravity,
                    "is_link",
                    side_effect=lambda p, s=target_suffix: str(p).endswith(s),
                ):
                    env.scenario([env.dir.reply(sid="agy-1")])
                    code, result = env.send(text="リンク確認")
                self.assertEqual(code, 0, result)
                self.assertIn("リンク", " ".join(result["notes"]))


if __name__ == "__main__":
    unittest.main()
