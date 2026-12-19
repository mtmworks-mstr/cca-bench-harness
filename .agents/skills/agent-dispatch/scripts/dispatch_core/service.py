from __future__ import annotations

import contextlib
import os
import re
import sys
from pathlib import Path

from . import discovery, guard
from .adapters.claude import _check_edit_target
from .adapters.transcripts import TranscriptUnavailable, check_child_id
from .common import (
    EXE_NAMES,
    FIVE_ITEMS,
    KIND_AUTO,
    KIND_MAIN,
    KIND_MANUAL,
    KIND_PREFLIGHT,
    MARK_HALT,
    MARK_MISMATCH,
    MARK_PENDING,
    MARK_UNCONFIRMED,
    PREFLIGHT_PROMPT,
    TARGET_OF,
    TRAILER,
    Outcome,
    Refused,
    SaveFailedAfterSend,
    _iso,
    _norm_path,
    _parse_preflight_answer,
    _validate_id,
    _validate_topic,
)
from .history import (
    ThemeStore,
    _ensure_git_ignored,
    _ensure_inside,
    _ensure_lock_safe,
    _git_root,
    _last_turn,
    _state_base,
    parent_lock,
    parent_lock_path,
    render_turn,
    save_backup,
    scan_parent,
)
from .process import ChildResult, _run_child, create_temp_dir, remove_temp_dir
from .registry import (
    ADAPTERS,
    _build_argv,
    _evaluate,
    _find_transcript,
    _format_stdin,
    _history_argv,
    _resolve_exe,
)


def _read_request(args) -> str:
    try:
        raw = (
            sys.stdin.buffer.read()
            if args.request_file == "-"
            else Path(args.request_file).read_bytes()
        )
        text = raw.decode("utf-8-sig")
    except (OSError, UnicodeDecodeError) as error:
        raise Refused(f"依頼文を UTF-8 で読めません: {error}") from error
    if not text.strip():
        raise Refused("依頼文が空です。")
    return text


def _check_five_items(text: str) -> None:
    missing = [
        name
        for name in FIVE_ITEMS
        if not re.search(rf"(?m)^#{{1,6}}\s*{re.escape(name)}", text)
    ]
    if missing:
        raise Refused("初回の依頼文に5項目の見出しが足りません: " + "、".join(missing))


def _rel(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root).as_posix()
    except ValueError:
        return path.name


class DispatchService:
    def __init__(self, args, root, path, exe, now, result):
        self.result = result
        self.store = ThemeStore(args, root, path, exe, now)

    def __getattr__(self, name):
        return getattr(self.store, name)

    def selected_candidate(self):
        candidates, errors = discovery.discover(self.target, self.root)
        matches = [c for c in candidates if c["id"] == self.args.candidate_id]
        if len(matches) != 1:
            raise guard.GuardError("選択した候補が消失または変更されました。再選択してください。")
        return matches[0]

    def send_turn(
        self,
        kind: str,
        prompt: str,
        preflight: bool,
        edit_text: str | None,
        result_note: str = "",
        edit_path: str | None = None,
    ) -> Outcome:
        session_id = None if preflight else self.fm["target_session_id"]
        request_number = self.fm["request_number"]
        number = len(self.blocks) + 1
        temp_dir = create_temp_dir()
        last_message = temp_dir / "last-message.txt"
        try:
            argv, perm = _build_argv(
                self.target,
                self.exe,
                session_id,
                preflight,
                bool(edit_text),
                last_message,
                edit_path,
            )
            if edit_text and not preflight:
                perm += f"（ユーザー許可の原文: {edit_text}）"
            turn = {
                "at": _iso(self.now()),
                "kind": kind,
                "req": request_number,
                "child": session_id,
                "perm": perm,
                "argv": _history_argv(self.target, argv),
                "sent": prompt,
                "answer": "（送信前に保存。回答は未記録）",
                "result": f"{MARK_PENDING} 送信前に保存した。この記録のままなら、送信済みか不明{result_note}",
            }
            candidate = self.selected_candidate()
            with guard.protected(candidate["path"], candidate["sha256"]):
                self.blocks.append(render_turn(number, turn))
                self.store.save_before_send()
                try:
                    child = _run_child(
                        argv,
                        _format_stdin(self.target, prompt),
                        self.root,
                        self.args.timeout,
                    )
                except KeyboardInterrupt:
                    child = ChildResult(None, interrupted=True)
                except OSError as error:
                    child = ChildResult(
                        127, stderr=str(error).encode("utf-8", errors="replace")
                    )
            outcome = _evaluate(self.target, child, last_message, preflight, session_id)
        finally:
            remove_temp_dir(temp_dir)
        if preflight and outcome.ok:
            self._verify_preflight(outcome)
        turn["child"] = session_id or outcome.cli_id
        turn["answer"] = outcome.answer or "応答なし"
        turn["result"] = self._result_text(outcome, preflight) + result_note
        self.blocks[-1] = render_turn(number, turn)
        if preflight and outcome.ok:
            self.fm["target_session_id"] = outcome.cli_id
            self.fm["target_session_log_path"] = outcome.log_path
        try:
            self.store._save()
        except OSError as error:
            raise SaveFailedAfterSend(outcome, error) from error
        self._backup_transcript(outcome, session_id)
        return outcome

    def _backup_transcript(self, outcome: Outcome, session_id: str | None) -> None:
        """概要の保存（_save）が成功した後で、子の生ログの最新1本を保存する（親ロックの下）。

        どんな例外も送信結果・終了コード・再送禁止に影響させない。結果は notes にだけ載せる。
        notes には正本の絶対パス・生ログの内容・OS のエラー文を入れない。失敗時は旧バックアップを保持する。
        """
        try:
            note = self._try_backup(outcome, session_id)
        except TranscriptUnavailable as error:
            note = (
                f"生ログのバックアップ: 未取得（{error.reason}。旧バックアップは保持）"
            )
        except Refused:
            note = "生ログのバックアップ: 未取得（保存先の安全確認に失敗した。旧バックアップは保持）"
        except OSError:
            note = (
                "生ログのバックアップ: 未取得（保存に失敗した。旧バックアップは保持）"
            )
        except Exception:  # noqa: BLE001 - K1: 想定外の例外も送信結果に影響させない
            note = (
                "生ログのバックアップ: 未取得（想定外のエラー。旧バックアップは保持）"
            )
        with contextlib.suppress(Exception):
            outcome.notes.append(note)

    def _try_backup(self, outcome: Outcome, session_id: str | None) -> str:
        child_id = session_id or outcome.cli_id
        if outcome.unconfirmed or outcome.mismatch:
            return "生ログのバックアップ: 未取得（子 ID が確認できていない）"
        if not outcome.ok:
            return "生ログのバックアップ: 未取得（このターンが成功していない）"
        if not child_id:
            return "生ログのバックアップ: 未取得（子 ID が確認できていない）"
        if session_id and outcome.cli_id and outcome.cli_id != session_id:
            return "生ログのバックアップ: 未取得（子 ID が保存済みの ID と一致しない）"
        check_child_id(child_id)
        found = _find_transcript(self.target, child_id)
        claimed = self.fm.get("target_session_log_path")
        if claimed and _norm_path(claimed) != _norm_path(str(found.path)):
            raise TranscriptUnavailable(
                "申告されたログパスが ID で見つけた正本と一致しない"
            )
        save_backup(self.root, _state_base(self.root), self.path, child_id, found.data)
        cut = "、末尾の不完全な行は除いた" if found.truncated else ""
        return f"生ログのバックアップ: 更新した（{found.lines} 行{cut}）"

    def _verify_preflight(self, outcome: Outcome) -> None:
        answer = _parse_preflight_answer(outcome.answer)
        if answer["session_id"] is None:
            outcome.ok, outcome.reason = False, "回答の session_id が未確認または欠損"
        elif answer["session_id"] != outcome.cli_id:
            outcome.ok, outcome.reason = (
                False,
                "回答の session_id が CLI 出力の ID と一致しない",
            )
        elif answer["cwd"] is None:
            outcome.ok, outcome.reason = False, "回答の cwd が未確認または欠損"
        elif _norm_path(answer["cwd"]) != _norm_path(str(self.root)):
            outcome.ok, outcome.reason = (
                False,
                "回答の cwd が呼出し時の Git ルートと一致しない",
            )
        if not outcome.ok:
            return
        log_path = answer["log_path"]
        confirmed = None
        if log_path:
            with contextlib.suppress(OSError, ValueError):
                if Path(log_path).is_file():
                    confirmed = log_path
        outcome.log_path = confirmed
        outcome.notes.append(
            "ログパス: "
            + ("確認済み" if confirmed else "回答で確認できなかった（未確認）")
        )

    @staticmethod
    def _result_text(outcome: Outcome, preflight: bool) -> str:
        if outcome.mismatch:
            return f"{MARK_MISMATCH} {outcome.reason}。以後の自動返信を止め、このテーマへの送信を拒否する"
        if not outcome.ok:
            return f"{MARK_HALT} {outcome.reason}。再送も新規プリフライトもしない"
        if preflight:
            return "ID・作業ディレクトリを照合済み。" + "。".join(outcome.notes)
        if outcome.unconfirmed:
            return f"{MARK_UNCONFIRMED} {'。'.join(outcome.notes)}。自動返信はせず、手動の後続は ID 未確認の確認後に送る"
        return "成功。再開出力の ID は保存済み ID と一致"

    def _send_locked(
        self, text: str, root: Path, notes: list[str], exists: bool
    ) -> tuple[int, dict]:
        args = self.args
        if exists:
            self.store.load_state()
        else:
            self.store.new_state()
        fm = self.fm
        if args.kind == "auto" and fm.get("candidate_id") != args.candidate_id:
            raise Refused("自動返信の候補 ID が最新の手動依頼と一致しません。手動依頼で再開してください。")
        candidate = self.selected_candidate()
        guard.probe(self.target, candidate["path"], candidate["sha256"])
        last = _last_turn(self.blocks)
        last_result = (last or {}).get("result") or ""

        if not exists:
            if args.kind != "request":
                raise Refused("新規テーマの最初は --kind request で送ります。")
            _check_five_items(text)
            outcome = self.send_turn(KIND_PREFLIGHT, PREFLIGHT_PROMPT, True, None)
            if not outcome.ok:
                return 3, self.result(
                    False,
                    "failed",
                    "unknown",
                    f"プリフライトに失敗しました: {outcome.reason}。本題は送っていません。",
                    state_file=_rel(root, self.path),
                    child_session_id=outcome.cli_id,
                    notes=outcome.notes,
                    stderr_tail=outcome.stderr_tail,
                )
            notes.extend(outcome.notes)
            kind, first = KIND_MAIN, True
        else:
            if fm["target_session_id"] is None:
                raise Refused(
                    "このテーマはプリフライトが完了していません。新しいテーマキーで始めてください（ユーザーの指示が必要）。"
                )
            if last_result.startswith(MARK_MISMATCH):
                raise Refused(
                    "このテーマは再開時の ID 不一致で停止しています。新しいテーマキーで始めてください（ユーザーの指示が必要）。"
                )
            first = fm["request_number"] == 0
            if first:
                if args.kind != "request":
                    raise Refused(
                        "このテーマはまだ本題を送っていません。--kind request で送ります。"
                    )
                _check_five_items(text)
                kind = KIND_MAIN
            else:
                kind = KIND_AUTO if args.kind == "auto" else KIND_MANUAL
            if (
                kind == KIND_MANUAL
                and last_result.startswith(MARK_UNCONFIRMED)
                and not args.ack_unconfirmed_id
            ):
                raise Refused(
                    "直前の再開で子の ID を確認できませんでした。ユーザーに示してから --ack-unconfirmed-id を付けて送ります。"
                )
            if kind == KIND_AUTO and last_result.startswith(
                (MARK_HALT, MARK_UNCONFIRMED, MARK_PENDING)
            ):
                raise Refused(
                    "直前のターンが停止・ID 未確認・結果不明のため、自動返信はできません。"
                )

        if args.edit_path is not None:
            # 本題・手動後続の直前に、入力規則と拒否リストを確かめ直す（request_number の加算より前）。
            try:
                _check_edit_target(root, args.edit_path)
            except Refused as refusal:
                if not first:
                    raise
                return 3, self.result(
                    False,
                    "main_not_sent",
                    "preflight_only",
                    f"本題の直前の検証に失敗しました: {refusal}。プリフライトは完了していますが、本題は送っていません。"
                    "条件を直して、同じテーマキーで --kind request を送れます。",
                    state_file=_rel(root, self.path),
                    child_session_id=fm["target_session_id"],
                    notes=notes,
                )

        if kind == KIND_AUTO:
            if fm["auto_replies_used"] >= fm["auto_replies_allowed"]:
                if not args.extra_permission:
                    raise Refused(
                        "この依頼の自動返信の枠を使い切りました。追加するにはユーザー発言の原文を --extra-permission で渡します。"
                    )
                fm["auto_replies_allowed"] += 2
                notes.append("追加許可の原文: " + args.extra_permission)
            elif args.extra_permission:
                raise Refused("--extra-permission は枠を使い切った後にだけ使えます。")
            fm["auto_replies_used"] += 1
        else:
            fm["request_number"] += 1
            fm["auto_replies_used"] = 0
            fm["auto_replies_allowed"] = 2
            fm["candidate_id"] = args.candidate_id

        prompt = text.rstrip("\n") + TRAILER
        if self.target == "claude":
            prompt += (
                f"- この依頼の実行には {int(args.timeout)} 秒の上限があり、超えると中断されて回答は届きません。"
                "上限内に終わらない見込みなら、そこまでの結果と残りの作業を回答してください。\n"
            )
        note = (
            f"。追加許可の原文: {args.extra_permission}"
            if kind == KIND_AUTO and args.extra_permission
            else ""
        )
        try:
            outcome = self.send_turn(
                kind, prompt, False, args.allow_edit, note, args.edit_path
            )
        except guard.GuardError as error:
            if not first:
                raise Refused(str(error)) from error
            return 3, self.result(False, "main_not_sent", "preflight_only",
                f"本題の直前の検証に失敗しました: {error}。本題は送っていません。",
                state_file=_rel(root, self.path), child_session_id=fm["target_session_id"], notes=notes)
        info = {
            "state_file": _rel(root, self.path),
            "child_session_id": fm["target_session_id"],
            "turn": len(self.blocks),
            "request_number": fm["request_number"],
            "auto_replies_used": fm["auto_replies_used"],
            "auto_replies_allowed": fm["auto_replies_allowed"],
            "answer": outcome.answer,
            "notes": notes + outcome.notes,
            "stderr_tail": outcome.stderr_tail,
        }
        if outcome.ok:
            info["id_confirmed"] = not outcome.unconfirmed
            return 0, self.result(True, "ok", True, "送信しました。", **info)
        return 3, self.result(
            False,
            "failed",
            "unknown",
            f"再開に失敗しました: {outcome.reason}。再送も新規プリフライトもしていません。",
            **info,
        )


_PARENT_ENV_VARS = {
    "codex": "CODEX_THREAD_ID",
    "claude": "CLAUDE_CODE_SESSION_ID",
    "antigravity": "ANTIGRAVITY_CONVERSATION_ID",
}


def cmd_send(args, cwd: Path, now, result) -> tuple[int, dict]:
    topic = _validate_topic(args.topic)
    if args.parent_id_from_env:
        variable = _PARENT_ENV_VARS[args.caller]
        if args.parent_id:
            raise Refused("--parent-id と --parent-id-from-env は同時に使えません。")
        args.parent_id = os.environ.get(variable)
        if not args.parent_id:
            raise Refused(f"環境変数 {variable} がないため親 ID を取得できません。")
    if not args.parent_id:
        raise Refused("親 ID が必要です（--parent-id）。")
    parent_id = _validate_id(args.parent_id, "親 ID")
    target = args.target or TARGET_OF.get(args.caller)
    if not target:
        raise Refused(
            f"{args.caller} が親のときは --target で依頼先を指定してください。"
        )
    if target == args.caller:
        raise Refused(
            "同種の CLI への依頼は対象外です。異種の CLI だけを指定できます。"
        )
    args.target = target
    ADAPTERS[target].validate_permissions(args)
    if args.extra_permission is not None and (
        args.kind != "auto" or not args.extra_permission.strip()
    ):
        raise Refused(
            "--extra-permission は --kind auto で、ユーザー発言の原文とともに使います。"
        )
    text = _read_request(args)
    root = _git_root(cwd)
    candidates, errors = discovery.discover(target, root)
    selected = [c for c in candidates if c["id"] == args.candidate_id]
    if len(selected) != 1:
        raise Refused("選択した候補が消失または変更されました。再選択してください。" + (" " + "; ".join(errors) if errors else ""))
    candidate = selected[0]
    exe = candidate["path"]
    if target == "claude" and args.edit_path is not None:
        args.edit_path = _check_edit_target(root, args.edit_path)
    base = _state_base(root)
    lock_path = parent_lock_path(base, parent_id)
    _ensure_lock_safe(root, base, lock_path)
    with parent_lock(lock_path, args.lock_timeout):
        # 親ロックを取ってから、探索・照合・月の確定・保存・子の実行までを行う。
        scan = scan_parent(base, args.caller, parent_id, topic, target)
        existing = scan.existing
        if existing:
            path = existing
        else:
            if scan.month:
                year, month = scan.month
            else:
                moment = now()  # 履歴がない親の初回だけ、月の確定に一度呼ぶ。
                year, month = f"{moment:%Y}", f"{moment:%m}"
            path = base / year / month / parent_id / target / f"{topic}.md"
        _ensure_inside(base, path)
        _ensure_git_ignored(root, path)
        theme = DispatchService(args, root, path, exe, now, result)
        notes: list[str] = ["探索診断: " + error for error in errors]
        try:
            return theme._send_locked(text, root, notes, existing is not None)
        except guard.GuardError as error:
            raise Refused(str(error)) from error
        except SaveFailedAfterSend as failure:
            outcome = failure.outcome
            return 4, result(
                outcome.ok,
                "save_failed",
                True if outcome.ok else "unknown",
                f"送信後の履歴保存に失敗しました。再送はしません: {failure.error}",
                answer=outcome.answer,
                child_session_id=outcome.cli_id,
                state_file=_rel(root, path),
                notes=outcome.notes,
            )
