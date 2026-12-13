"""Inject repository memory, request a one-time maintenance suggestion and nudge memory recording."""
import contextlib
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import tempfile

ENVIRONMENT = 'claude'
ROOT = Path(__file__).absolute().parents[2]
INDEX = ROOT / '.repository-state/memory/index.md'
# Shared generation logic lives in harness.py next to this hook (the script, not ROOT, so a test ROOT still works).
HARNESS = Path(__file__).absolute().parents[2] / '.harness/scripts/harness.py'
STATE = ROOT / '.repository-state/memory-context'
# Like STOP_TEXT, this only sends an instruction; it does not confirm that the text was displayed or acted on.
NOTICE = '経験知の索引が100行以上です。今回の返信で、経験知の整理・最適化のため repository-memory Skill の改善ループを検討するよう、ユーザーに一度だけ提案してください。'
# Default values; the source of truth is the settings file below (read on every Stop).
STOP_INTERVAL = 10  # N: turns between nudges
STOP_MAX_PROMPTS = 3  # K: nudges while the summary stays unchanged
STOP_WORK_INTERVAL = 3  # M: minimum turns between nudges triggered by work signs
STOP_WORK_TOOLS = 5  # T: tool calls in one turn that count as a work sign
STOP_CONFIG = '.agents/skills/repository-memory/references/stop-nudge.json'
TRANSCRIPT_TAIL = 512 * 1024
EDIT_TOOLS = {'Edit', 'Write', 'MultiEdit', 'NotebookEdit', 'apply_patch'}
SUBAGENT_TOOLS = {'Agent', 'Task', 'spawn_agent', 'wait_agent'}
SCAN_LIMIT = 100
OUTPUT_LIMIT = 10000
# Session folders: sessions/YYYY/MM/<name> and the legacy sessions/<name>. Anything else (uv.cache ...) is not counted.
SESSION_NAME = re.compile(r'\d{4}-\d{2}-\d{2}-s-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z')
YEAR_NAME = re.compile(r'\d{4}\Z')
MONTH_NAME = re.compile(r'\d{2}\Z')
# Fixed lines only: full/half-width colon, surrounding spaces allowed, exact value.
PENDING_LINE = re.compile(r'^-\s*記録状態\s*[：:]\s*作業中\s*$')
SESSION_LINE = re.compile(r'^-\s*実際のセッションID\s*[：:]\s*(.*?)\s*$')
# The hook only sends an instruction; it does not guarantee display or execution.
PREFIX = 'リポジトリの経験知索引です。作業に関係する項目から必要な記録を確認してください。\n'
STALE_NOTE = '索引の更新に失敗したため、前回の生成物を使っています。\n'
BUILD_GUIDE = '索引を生成できませんでした（{reason}）。次のコマンドで生成してください: {command}\n'
REASON_MAX = 200
HARNESS_COMMAND = ('./.venv/Scripts/python.exe' if os.name == 'nt' else './.venv/bin/python') + ' -X utf8 .harness/scripts/harness.py memory build'
# The text only sends an instruction; it does not confirm display or execution. It names the repository-memory Skill
# section that holds the steps (the source of truth) and the session-ID line to copy. It is filled by
# str.format(session=...), so it must not contain literal braces.
STOP_TEXT = (
    '経験知の記録の確認です。repository-memory Skill の「Stop の促しを受けたとき」に従ってください。\n'
    '書き写す行: - 実際のセッションID：{session}'
)


def dumps(value):
    # Codex commandWindows runs through Windows PowerShell 5.1, which re-decodes native stdout
    # as the console code page, so Codex output is ASCII-only JSON (backslash-u escapes).
    return json.dumps(value, ensure_ascii=ENVIRONMENT == 'codex')


def emit(event, context):
    print(dumps({'hookSpecificOutput': {'hookEventName': event, 'additionalContext': context}}))


@contextlib.contextmanager
def lock_file(path):
    with path.open('a+b') as f:
        if os.name == 'nt':
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield f
        finally:
            if os.name == 'nt':
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(f, fcntl.LOCK_UN)


def count_lines(text):
    """Count lines separated by LF; a trailing LF does not add a line."""
    if not text:
        return 0
    parts = text.split('\n')
    return len(parts) - 1 if parts[-1] == '' else len(parts)


def state_key(payload):
    session = payload.get('session_id')
    if not isinstance(session, str) or not session:
        return None
    return hashlib.sha256(session.encode()).hexdigest()


def reset(payload, env):
    """Delete existing state only; never create the directory or the lock."""
    key = state_key(payload)
    if key is None:
        return
    directory = STATE / env
    paths = [directory / (key + suffix) for suffix in ('.json', '-stop.json')]
    if not any(path.exists() for path in paths):
        return
    with lock_file(directory / (key + '.lock')):
        for path in paths:
            path.unlink(missing_ok=True)


def write_state(directory, key, name, data):
    fd, temp = tempfile.mkstemp(dir=directory, prefix=key, suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(data, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, directory / name)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def _session_dirs():
    """Session folders newest name first: sessions/YYYY/MM/<name> plus the legacy sessions/<name>.

    Returns ([(name, path)], incomplete); the list may stop early once more than SCAN_LIMIT are known."""
    base = ROOT / '.repository-state/memory/sessions'
    incomplete = False

    def children(path, pattern):
        nonlocal incomplete
        try:
            with os.scandir(path) as entries:
                return sorted((e for e in entries if e.is_dir(follow_symlinks=False) and pattern.match(e.name)), key=lambda e: e.name, reverse=True)
        except FileNotFoundError:
            return []
        except OSError:
            incomplete = True
            return []

    found = [(e.name, Path(e.path)) for e in children(base, SESSION_NAME)]
    nested = 0
    for year in children(base, YEAR_NAME):
        for month in children(year.path, MONTH_NAME):
            for entry in children(month.path, SESSION_NAME):
                found.append((entry.name, Path(entry.path)))
                nested += 1
            if nested > SCAN_LIMIT:
                break
        if nested > SCAN_LIMIT:
            break
    found.sort(key=lambda item: item[0], reverse=True)
    return found, incomplete


def scan_summaries():
    """Bounded read-only scan: session folders only, newest name first, at most 100.

    Returns ([(name, content, mtime_ns)], incomplete)."""
    found = []
    directories, incomplete = _session_dirs()
    if len(directories) > SCAN_LIMIT:
        incomplete = True
    for name, directory in directories[:SCAN_LIMIT]:
        path = directory / 'summary.md'
        try:
            if path.is_symlink():
                incomplete = True
                continue
            info = path.stat()
            if info.st_size > 65536:
                incomplete = True
                continue
            content = path.read_text(encoding='utf-8-sig')
        except FileNotFoundError:
            continue
        except (OSError, UnicodeError):
            incomplete = True
            continue
        found.append((name, content, info.st_mtime_ns))
    return found, incomplete


ID_NOTE = 'フォルダ名の s- は記録用の ID で、「実際のセッションID」行の値（プラットフォームの ID）とは別です。'
OWN_GUIDE = ('このセッションの記録が作業中のまま残っています。現行の指示と権限（保存の禁止など）を確かめてから、'
             'repository-memory Skill の「再開と作業中の記録の復旧」に従って続きを書いてください。' + ID_NOTE + '\n')


def _names(label, names):
    return label + ': ' + ', '.join(names[:10]) + (' 他' if len(names) > 10 else '') + '\n'


def pending_records(session=None):
    """Bounded read-only detection: (own, others, incomplete); a match is not proof of abandonment.

    A record is the session's own when its session-ID line equals session exactly; without a session all are others.
    Only own and incomplete are announced; others are detected and kept apart but never put into the notice."""
    summaries, incomplete = scan_summaries()
    own = []
    others = []
    for name, content, _ in summaries:
        lines = content.splitlines()
        if not any(PENDING_LINE.match(line) for line in lines):
            continue
        mine = isinstance(session, str) and session != '' and any(
            (match := SESSION_LINE.match(line)) and match.group(1) == session for line in lines)
        (own if mine else others).append(name)
    return own, others, incomplete


def pending_text(own, incomplete):
    """The session's own group (a guidance line and one name line, at most 10 names and a 'more' marker) and the incomplete line."""
    result = ''
    if own:
        result += OWN_GUIDE + _names('このセッションの記録', own)
    if incomplete:
        result += '走査は上限または読取エラーで不完全です。手動で確認してください。\n'
    return result


def pending_context(session=None):
    """The notice text for SessionStart; empty when there is no own record and the scan is complete."""
    own, _, incomplete = pending_records(session)
    return pending_text(own, incomplete)


def matching_summary_mtime(session):
    """mtime_ns of the newest summary whose session-ID line equals session, else None."""
    summaries, _ = scan_summaries()
    for _, content, mtime in summaries:
        for line in content.splitlines():
            match = SESSION_LINE.match(line)
            if match and match.group(1) == session:
                return mtime
    return None


def _tail_rows(path):
    """Last rows of a JSONL file read from a bounded tail; None when unreadable."""
    with open(path, 'rb') as stream:
        stream.seek(0, 2)
        size = stream.tell()
        stream.seek(max(0, size - TRANSCRIPT_TAIL))
        data = stream.read()
    if size > len(data):
        data = data[data.find(b'\n') + 1:]
    rows = []
    for row in data.splitlines():
        try:
            item = json.loads(row.decode('utf-8-sig'))
        except (ValueError, UnicodeError):
            continue
        if isinstance(item, dict):
            rows.append(item)
    return rows


def _claude_turn(rows):
    """(edit, error, subagent, tool_calls) of the turn after the last user input."""
    start = 0
    for index, item in enumerate(rows):
        message = item.get('message')
        if item.get('type') != 'user' or item.get('isSidechain') is True or item.get('isMeta') is True                 or 'toolUseResult' in item or not isinstance(message, dict):
            continue
        content = message.get('content')
        if isinstance(content, str) or (isinstance(content, list) and any(
                isinstance(b, dict) and b.get('type') == 'text' for b in content)):
            start = index + 1
    edit = error = subagent = False
    calls = 0
    for item in rows[start:]:
        message = item.get('message')
        if item.get('isSidechain') is True or not isinstance(message, dict) or not isinstance(message.get('content'), list):
            continue
        for block in message['content']:
            if not isinstance(block, dict):
                continue
            if item.get('type') == 'assistant' and block.get('type') == 'tool_use':
                calls += 1
                edit = edit or block.get('name') in EDIT_TOOLS
                subagent = subagent or block.get('name') in SUBAGENT_TOOLS
            elif item.get('type') == 'user' and block.get('type') == 'tool_result' and block.get('is_error') is True:
                error = True
    return edit, error, subagent, calls


def _codex_turn(rows):
    """Same tuple for Codex rollouts; a turn starts at the last task_started event."""
    start = 0
    for index, item in enumerate(rows):
        payload = item.get('payload')
        if item.get('type') == 'event_msg' and isinstance(payload, dict) and payload.get('type') == 'task_started':
            start = index + 1
    edit = error = subagent = False
    calls = 0
    for item in rows[start:]:
        payload = item.get('payload')
        if not isinstance(payload, dict):
            continue
        kind = payload.get('type')
        if item.get('type') == 'response_item' and kind in ('function_call', 'custom_tool_call'):
            calls += 1
            name = payload.get('name')
            edit = edit or name in EDIT_TOOLS or '*** Begin Patch' in str(payload.get('input') or payload.get('arguments') or '')
            subagent = subagent or name in SUBAGENT_TOOLS
        elif item.get('type') == 'response_item' and kind == 'custom_tool_call_output':
            error = error or 'Script failed' in str(payload.get('output'))[:300]
        elif item.get('type') == 'event_msg' and kind == 'patch_apply_end' and payload.get('success') is False:
            error = True
        elif item.get('type') == 'event_msg' and kind == 'exec_command_end' and isinstance(payload.get('exit_code'), int)                 and not isinstance(payload.get('exit_code'), bool) and payload['exit_code'] != 0:
            error = True
    return edit, error, subagent, calls


def work_signal(payload, env, tools=STOP_WORK_TOOLS):
    """True when this turn shows edits, errors, subagent results or many tool calls.

    Any read or format problem returns False so a failure never adds nudges."""
    raw = payload.get('transcript_path')
    if not isinstance(raw, str) or not raw:
        return False
    try:
        rows = _tail_rows(raw)
        edit, error, subagent, calls = (_codex_turn if env == 'codex' else _claude_turn)(rows)
    except (OSError, ValueError, TypeError, AttributeError):
        return False
    return edit or error or subagent or calls >= tools


def stop_settings():
    """(N, M, K, T) from the settings file; each invalid or missing key falls back to its default."""
    defaults = {'interval_turns': STOP_INTERVAL, 'work_interval_turns': STOP_WORK_INTERVAL,
                'max_prompts_without_update': STOP_MAX_PROMPTS, 'work_tool_calls': STOP_WORK_TOOLS}
    try:
        loaded = json.loads((ROOT / STOP_CONFIG).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        loaded = None
    if not isinstance(loaded, dict):
        loaded = {}
    values = {}
    for key, default in defaults.items():
        value = loaded.get(key)
        values[key] = value if isinstance(value, int) and not isinstance(value, bool) and value >= 1 else default
    return (values['interval_turns'], values['work_interval_turns'],
            values['max_prompts_without_update'], values['work_tool_calls'])


def stop_prompt(payload, env):
    """Return the nudge text or None. Writes only the Git-ignored execution state."""
    if payload.get('stop_hook_active') or payload.get('agent_id'):
        return None
    session = payload.get('session_id')
    key = state_key(payload)
    if key is None:
        return None
    interval, work_interval, max_prompts, work_tools = stop_settings()
    directory = STATE / env
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (key + '-stop.json')
    with lock_file(directory / (key + '.lock')):
        state = {'turns': 0, 'last_prompt_turn': 0, 'prompts': 0, 'summary_mtime': None}
        try:
            loaded = json.loads(path.read_text(encoding='utf-8'))
            if isinstance(loaded, dict):
                state.update({k: loaded[k] for k in state if k in loaded})
        except (OSError, ValueError):
            pass
        state['turns'] += 1
        mtime = matching_summary_mtime(session)
        if mtime is not None and mtime != state['summary_mtime']:
            # The summary for this session appeared or changed: restart the interval.
            state.update(summary_mtime=mtime, prompts=0, last_prompt_turn=state['turns'])
            text = None
        elif state['prompts'] < max_prompts and (
                state['turns'] - state['last_prompt_turn'] >= interval
                or ((state['last_prompt_turn'] == 0 or state['turns'] - state['last_prompt_turn'] >= work_interval)
                    and work_signal(payload, env, work_tools))):
            state['prompts'] += 1
            state['last_prompt_turn'] = state['turns']
            text = STOP_TEXT.format(session=session)
        else:
            text = None
        # State first: a missed nudge is preferred over a duplicate one.
        write_state(directory, key, path.name, state)
    return text


def json_length(text):
    """Length of text inside a JSON string, escapes included (the cap counts decoded output, escapes grow it)."""
    return len(json.dumps(text, ensure_ascii=False)) - 2


def output_size(event, text):
    # Count the decoded text, not the wire form: Claude caps output characters and Codex caps
    # additionalContext after JSON decoding, so escapes must not shrink the budget.
    return len(json.dumps({'hookSpecificOutput': {'hookEventName': event, 'additionalContext': text}}, ensure_ascii=False)) + 2


def prefix_budget():
    """Room left for the index: the output cap minus the longest text that can precede it.

    The longest prefix is the pending note (the own group with 10 names and the 'more' marker, and the incomplete line),
    the guidance and the JSON envelope. The index is judged on its own length, so the pending list never changes how it is passed."""
    names = ['0000-00-00-s-' + '0' * 36] * 11
    longest_pending = pending_text(names, True)
    guide = BUILD_GUIDE.format(reason='x' * REASON_MAX, command=HARNESS_COMMAND)
    return OUTPUT_LIMIT - output_size('SubagentStart', '') - json_length(longest_pending + PREFIX + max(STALE_NOTE, guide, key=len))


def load_harness():
    spec = importlib.util.spec_from_file_location('harness_memory', HARNESS)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look the defining module up here
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(spec.name, None)
        raise
    return module


def start_context(event, session=None):
    """Text to inject at SessionStart and SubagentStart; generates the index first when it is out of date."""
    harness = None
    failure = None
    status = None
    try:
        harness = load_harness()
        status = harness.memory_ensure(ROOT)
    except Exception as exc:  # generation must never stop a session; fall back to what exists
        failure = ('%s: %s' % (type(exc).__name__, exc)).replace('\n', ' ')[:REASON_MAX]
    pending = pending_context(session) if event == 'SessionStart' else ''
    try:
        index = INDEX.read_text(encoding='utf-8-sig')
    except (OSError, UnicodeError):
        index = None
    budget = prefix_budget()
    if index is not None:
        note = STALE_NOTE if failure else ''
        if json_length(index) < budget:
            return pending + PREFIX + note + index
        text = harness.memory_overflow_text(index, budget) if harness else '索引が長いため全文は載せません。作業で使う Skill のファイルを読んでください（.repository-state/memory/index/）。'
        return pending + PREFIX + note + text
    if status == 'skipped':
        return pending
    guide = BUILD_GUIDE.format(reason=failure or '生成物がありません', command=HARNESS_COMMAND)
    listing = ''
    if harness is not None:
        try:
            listing = harness.memory_fallback(ROOT, budget)
        except Exception:
            listing = ''
    return pending + PREFIX + (listing + '\n' if listing else '') + guide


def main():
    env = ENVIRONMENT
    payload = json.load(sys.stdin)
    if not isinstance(payload, dict):
        return
    event = payload.get('hook_event_name')
    if event not in ('SessionStart', 'Stop', 'SubagentStart', 'UserPromptSubmit'):
        return
    if event == 'Stop':
        text = stop_prompt(payload, env)
        if env == 'codex':
            # Codex expects JSON on stdout for Stop; {} carries no decision.
            print(dumps({'decision': 'block', 'reason': text} if text else {}))
        elif text:
            emit(event, text)
        return
    if event == 'UserPromptSubmit' and payload.get('agent_id'):
        return
    if event == 'SessionStart' and payload.get('source') in ('clear', 'fork'):
        reset(payload, env)
    if event != 'UserPromptSubmit':
        context = start_context(event, payload.get('session_id'))
        if context:
            emit(event, context)
        return
    try:
        index = INDEX.read_text(encoding='utf-8-sig')
    except (OSError, UnicodeError):
        return
    if count_lines(index) < 100:
        return
    key = state_key(payload)
    if key is None:
        return
    directory = STATE / env
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (key + '.json')
    with lock_file(directory / (key + '.lock')):
        if path.exists():
            return
        # State first: a missed notice is preferred over a duplicate one.
        write_state(directory, key, path.name, {'instruction_sent': True})
        emit(event, NOTICE)
        sys.stdout.flush()


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, TypeError, IndexError):
        pass
