import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
import uuid
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
MODULES = {}
for env in ('codex', 'claude'):
    spec = importlib.util.spec_from_file_location('memory_stop_' + env, ROOT / ('.' + env) / 'hooks/memory_context.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    MODULES[env] = module

ID_LINE = '- 実際のセッションID：'


def sname(label, date='2026-01-01'):
    """A valid session folder name (YYYY-MM-DD-s-<uuid>) derived from a short label."""
    return '%s-s-%s' % (date, uuid.uuid5(uuid.NAMESPACE_DNS, label))


def num_name(i):
    """Names that sort by i within one date."""
    return '2026-01-01-s-%08x-0000-4000-8000-000000000000' % i


_REAL_REPLACE = os.replace


def _replace_with_retry(src, dst, attempts=10, delay=0.05):
    """os.replace that retries PermissionError.

    On Windows, antivirus/EDR can briefly hold the state file the Hook replaces
    many times in a row in these tests, and os.replace fails with WinError 5.
    The Hook itself is unchanged; only the tests ride over that transient lock.
    """
    for attempt in range(attempts):
        try:
            return _REAL_REPLACE(src, dst)
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(delay)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.memory = self.root / '.harness/state/memory'
        self.sessions = self.memory / 'sessions'
        self.sessions.mkdir(parents=True)
        self.state = self.root / '.harness/state/memory/context'
        for module in MODULES.values():
            for name, value in (('ROOT', self.root), ('INDEX', self.memory / 'index.md'), ('STATE', self.state)):
                p = patch.object(module, name, value)
                p.start()
                self.addCleanup(p.stop)
        # The Hook modules use the global os module, so this covers their state writes.
        p = patch.object(os, 'replace', _replace_with_retry)
        p.start()
        self.addCleanup(p.stop)

    def call(self, event='Stop', env='claude', session='sid-1', **extra):
        payload = {'hook_event_name': event, **extra}
        if session is not None:
            payload['session_id'] = session
        out = io.StringIO()
        with patch('sys.stdin', io.StringIO(json.dumps(payload))), patch('sys.stdout', out):
            MODULES[env].main()
        return out.getvalue()

    def nudged(self, out, env):
        if not out.strip():
            return False
        data = json.loads(out)
        if env == 'codex':
            return data.get('decision') == 'block'
        return bool(data['hookSpecificOutput']['additionalContext'])

    def run_turns(self, count, env='claude', **kw):
        return [self.nudged(self.call(env=env, **kw), env) for _ in range(count)]

    def write_summary(self, name, text):
        directory = self.sessions / name
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / 'summary.md'
        path.write_text(text, encoding='utf-8')
        return path

class StopTests(Base):
    def test_nudge_on_nth_turn_with_both_formats(self):
        for env in MODULES:
            with self.subTest(env=env):
                results = self.run_turns(10, env=env, session='n-' + env)
                self.assertEqual(results, [False] * 9 + [True])
        out = self.call(env='claude', session='fmt')
        for _ in range(9):
            out = self.call(env='claude', session='fmt')
        data = json.loads(out)
        self.assertEqual(set(data), {'hookSpecificOutput'})
        self.assertEqual(data['hookSpecificOutput']['hookEventName'], 'Stop')
        text = data['hookSpecificOutput']['additionalContext']
        self.assertIn(ID_LINE + 'fmt', text)
        for _ in range(9):
            out = self.call(env='codex', session='fmt')
        data = json.loads(self.call(env='codex', session='fmt'))
        self.assertEqual(set(data), {'decision', 'reason'})
        self.assertEqual(data['decision'], 'block')
        self.assertIn(ID_LINE + 'fmt', data['reason'])

    def test_codex_always_prints_json(self):
        for kw in ({}, {'stop_hook_active': True}, {'agent_id': 'a'}):
            self.assertEqual(json.loads(self.call(env='codex', **kw)), {})
        self.assertEqual(self.call(env='claude'), '')

    def test_stop_hook_active_and_agent_id_are_not_counted(self):
        for env in MODULES:
            with self.subTest(env=env):
                self.run_turns(30, env=env, session='a-' + env, stop_hook_active=True)
                self.run_turns(30, env=env, session='a-' + env, agent_id='sub')
                self.assertFalse((self.state / env).exists() and list((self.state / env).glob('*-stop.json')))
                self.assertEqual(self.run_turns(10, env=env, session='a-' + env), [False] * 9 + [True])

    def test_interval_and_limit_k(self):
        results = self.run_turns(60)
        self.assertEqual([i + 1 for i, r in enumerate(results) if r], [10, 20, 30])

    def test_matching_unchanged_summary_still_nudges_after_interval(self):
        self.write_summary(sname('a'), ID_LINE + 'sid-1\n')
        results = self.run_turns(40)
        # First sight of the summary restarts the interval; then it is unchanged.
        self.assertEqual([i + 1 for i, r in enumerate(results) if r], [11, 21, 31])

    def test_update_resets_count(self):
        path = self.write_summary(sname('a'), ID_LINE + 'sid-1\n')
        self.run_turns(35)
        old = path.stat().st_mtime_ns
        os.utime(path, ns=(old + 5_000_000_000, old + 5_000_000_000))
        results = self.run_turns(35)
        self.assertEqual([i + 1 for i, r in enumerate(results) if r], [11, 21, 31])

    def test_updated_summary_prevents_nudge_before_interval(self):
        path = self.write_summary(sname('a'), ID_LINE + 'sid-1\n')
        results = []
        for turn in range(1, 10):
            results.append(self.nudged(self.call(), 'claude'))
            old = path.stat().st_mtime_ns
            os.utime(path, ns=(old + 1_000_000_000, old + 1_000_000_000))
        self.assertEqual(results, [False] * 9)
        self.assertFalse(self.nudged(self.call(), 'claude'))

    def test_id_match_rules(self):
        cases = {
            'half': '- 実際のセッションID: sid-1',
            'spaces': '-  実際のセッションID ： sid-1  ',
        }
        for name, line in cases.items():
            self.write_summary(sname('x-' + name), line + '\n')
        # A matching summary exists, so the first turns restart the interval instead of nudging at 10.
        self.assertEqual(self.run_turns(10), [False] * 10)
        for other in ('sid-10', 'sid', 'x sid-1', 'sid-1 extra'):
            with self.subTest(other=other):
                results = self.run_turns(10, session=other)
                self.assertEqual(results, [False] * 9 + [True])

    def test_nonmatching_ids_stop_after_k(self):
        self.write_summary(sname('a'), ID_LINE + 'different\n')
        results = self.run_turns(100)
        self.assertEqual(sum(results), 3)

    def test_no_session_id_creates_nothing(self):
        for env in MODULES:
            self.call(env=env, session=None)
            self.call(env=env, session='')
        self.assertFalse(self.state.exists())

    def test_hook_does_not_write_memory(self):
        path = self.write_summary(sname('a'), '- 記録状態：作業中\n')
        before = sorted(str(p) for p in self.memory.rglob('*') if p != self.state and self.state not in p.parents)
        self.run_turns(25)
        self.assertEqual(sorted(str(p) for p in self.memory.rglob('*') if p != self.state and self.state not in p.parents), before)
        self.assertEqual(path.read_text(encoding='utf-8'), '- 記録状態：作業中\n')

    def test_state_write_failure_emits_nothing(self):
        self.run_turns(9)
        out = io.StringIO()
        with patch('sys.stdin', io.StringIO(json.dumps({'hook_event_name': 'Stop', 'session_id': 'sid-1'}))), patch('sys.stdout', out), patch.object(MODULES['claude'].os, 'replace', side_effect=OSError('x')):
            with self.assertRaises(OSError):
                MODULES['claude'].main()
        self.assertEqual(out.getvalue(), '')


def claude_rows(tools=(), error=False, prompt=True, extra=()):
    rows = []
    if prompt:
        rows.append({'type': 'user', 'message': {'role': 'user', 'content': 'do it'}})
    for name in tools:
        rows.append({'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'name': name, 'input': {}}]}})
        rows.append({'type': 'user', 'toolUseResult': {}, 'message': {'content': [
            {'type': 'tool_result', 'content': 'x', **({'is_error': True} if error else {})}]}})
    return rows + list(extra)


def codex_rows(calls=(), prompt=True, outputs=()):
    rows = []
    if prompt:
        rows.append({'type': 'event_msg', 'payload': {'type': 'task_started', 'turn_id': 't'}})
    for name, text in calls:
        rows.append({'type': 'response_item', 'payload': {'type': 'custom_tool_call', 'name': name, 'input': text}})
    for text in outputs:
        rows.append({'type': 'response_item', 'payload': {'type': 'custom_tool_call_output', 'output': text}})
    return rows


class WorkSignalTests(Base):
    def transcript(self, rows, name='t.jsonl'):
        path = self.root / name
        path.write_text(chr(10).join(json.dumps(r) for r in rows) + chr(10), encoding='utf-8')
        return str(path)

    def turn(self, env, rows, **kw):
        return self.nudged(self.call(env=env, transcript_path=self.transcript(rows), **kw), env)

    def test_claude_edit_on_first_turn_nudges(self):
        for tool in ('Edit', 'Write', 'MultiEdit', 'NotebookEdit'):
            with self.subTest(tool=tool):
                self.assertTrue(self.turn('claude', claude_rows([tool]), session='e-' + tool))

    def test_claude_consultation_only_does_not_nudge(self):
        rows = claude_rows(['Read', 'Grep', 'Read', 'Bash'])
        self.assertEqual([self.turn('claude', rows) for _ in range(9)], [False] * 9)

    def test_claude_error_subagent_and_tool_count(self):
        self.assertTrue(self.turn('claude', claude_rows(['Bash'], error=True), session='err'))
        self.assertTrue(self.turn('claude', claude_rows(['Agent']), session='sub'))
        self.assertFalse(self.turn('claude', claude_rows(['Read'] * 4), session='four'))
        self.assertTrue(self.turn('claude', claude_rows(['Read'] * 5), session='five'))

    def test_claude_only_current_turn_counts(self):
        old = claude_rows(['Edit'])
        rows = old + claude_rows(['Read'])
        self.assertFalse(self.turn('claude', rows))

    def test_codex_signs(self):
        patch_text = '*** Begin Patch' + chr(10) + '*** Add File: a' + chr(10) + '+x' + chr(10) + '*** End Patch'
        self.assertTrue(self.turn('codex', codex_rows([('exec', patch_text)]), session='p'))
        self.assertTrue(self.turn('codex', codex_rows([('apply_patch', 'x')]), session='ap'))
        self.assertTrue(self.turn('codex', codex_rows([('exec', 'ls')], outputs=['Script failed, Wall time 1']), session='f'))
        self.assertTrue(self.turn('codex', codex_rows([('wait_agent', '{}')]), session='w'))
        self.assertTrue(self.turn('codex', codex_rows([('exec', 'ls')] * 5), session='five'))
        self.assertFalse(self.turn('codex', codex_rows([('exec', 'ls')] * 4, outputs=['Script completed']), session='four'))
        old = codex_rows([('exec', patch_text)]) + codex_rows([('exec', 'ls')])
        self.assertFalse(self.turn('codex', old, session='old'))

    def test_interval_m_between_work_nudges(self):
        rows = claude_rows(['Edit'])
        results = [self.turn('claude', rows) for _ in range(9)]
        self.assertEqual([i + 1 for i, r in enumerate(results) if r], [1, 4, 7])

    def test_below_m_after_summary_update_does_not_nudge(self):
        path = self.write_summary(sname('a'), ID_LINE + 'sid-1' + chr(10))
        rows = claude_rows(['Edit'])
        self.assertFalse(self.turn('claude', rows))  # first sight restarts the interval
        self.assertEqual([self.turn('claude', rows) for _ in range(2)], [False, False])
        self.assertTrue(self.turn('claude', rows))
        old = path.stat().st_mtime_ns
        os.utime(path, ns=(old + 5_000_000_000, old + 5_000_000_000))
        self.assertEqual([self.turn('claude', rows) for _ in range(4)], [False, False, False, True])

    def test_k_limit_is_kept(self):
        results = [self.turn('claude', claude_rows(['Edit'])) for _ in range(60)]
        self.assertEqual(sum(results), 3)

    def test_unreadable_transcript_falls_back_to_turn_count(self):
        bad = self.root / 'bad.jsonl'
        bad.write_bytes(bytes([255, 254]) + b' not json' + bytes([10]) + b'{"type": 1}' + bytes([10]) + b'[1]' + bytes([10]))
        for kw in ({'transcript_path': str(self.root / 'missing.jsonl')}, {'transcript_path': str(bad)},
                   {'transcript_path': 5}, {}):
            for env in MODULES:
                with self.subTest(env=env, kw=kw):
                    results = self.run_turns(10, env=env, session='r-%s-%s' % (env, len(str(kw))), **kw)
                    self.assertEqual(results, [False] * 9 + [True])

    def test_n_turns_still_nudges_without_signs(self):
        rows = claude_rows(['Read'])
        results = [self.turn('claude', rows) for _ in range(10)]
        self.assertEqual(results, [False] * 9 + [True])

    def test_only_tail_is_read(self):
        filler = [{'type': 'x', 'pad': 'a' * 1000}] * 700
        path = self.transcript(claude_rows(['Read']) + filler + claude_rows(['Edit'], prompt=False))
        self.assertTrue(self.nudged(self.call(transcript_path=path), 'claude'))

    def test_state_contains_only_counters_with_and_without_work(self):
        self.write_summary(sname('a'), ID_LINE + 'sid-1\n- 記録状態：作業中\n秘密の内容\n')
        for env in MODULES:
            self.run_turns(3, env=env)
            rows = claude_rows(['Edit']) if env == 'claude' else codex_rows([('apply_patch', 'x')])
            self.turn(env, rows, session='work')
            files = list((self.state / env).glob('*-stop.json'))
            self.assertEqual(len(files), 2)
            for path in files:
                content = path.read_text(encoding='utf-8')
                self.assertEqual(set(json.loads(content)), {'turns', 'last_prompt_turn', 'prompts', 'summary_mtime'})
                self.assertNotIn('秘密', content)
        self.assertEqual([p for p in self.memory.rglob('*.json') if self.state not in p.parents], [])

    def test_text_names_skill_section(self):
        for module in MODULES.values():
            self.assertNotIn('保存してよいか', module.STOP_TEXT)
            self.assertIn('repository-memory Skill', module.STOP_TEXT)
            self.assertIn('「Stop の促しを受けたとき」', module.STOP_TEXT)

    def test_text_is_section_and_id_line(self):
        for module in MODULES.values():
            text = module.STOP_TEXT
            self.assertTrue(text.startswith('経験知の記録の確認です'))
            self.assertEqual(len(text.splitlines()), 2)
            self.assertEqual(text.count('{'), text.count('{session}'))  # only the placeholder uses a brace
            self.assertIn(ID_LINE + 'x', text.format(session='x'))


class StopSettingsTests(Base):
    CONFIG = '.agents/skills/repository-memory/references/stop-nudge.json'

    def config(self, data, raw=False):
        path = self.root / self.CONFIG
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data if raw else json.dumps(data), encoding='utf-8')

    def hits(self, count, env='claude', **kw):
        return [i + 1 for i, r in enumerate(self.run_turns(count, env=env, **kw)) if r]

    def test_n_from_file(self):
        self.config({'interval_turns': 2})
        for env in MODULES:
            with self.subTest(env=env):
                self.assertEqual(self.hits(6, env=env, session='n-' + env), [2, 4, 6])

    def test_k_from_file(self):
        self.config({'interval_turns': 2, 'max_prompts_without_update': 1})
        self.assertEqual(self.hits(10), [2])
        self.config({'interval_turns': 2, 'max_prompts_without_update': 5})
        self.assertEqual(self.hits(20, session='k5'), [2, 4, 6, 8, 10])

    def test_m_and_t_from_file(self):
        transcript = self.root / 't.jsonl'
        def turn(rows, session):
            transcript.write_text(chr(10).join(json.dumps(r) for r in rows) + chr(10), encoding='utf-8')
            return self.nudged(self.call(transcript_path=str(transcript), session=session), 'claude')
        self.config({'work_interval_turns': 5})
        results = [turn(claude_rows(['Edit']), 'm') for _ in range(12)]
        self.assertEqual([i + 1 for i, r in enumerate(results) if r], [1, 6, 11])
        self.config({'work_tool_calls': 2})
        self.assertTrue(turn(claude_rows(['Read'] * 2), 't2'))
        self.config({'work_tool_calls': 8})
        self.assertFalse(turn(claude_rows(['Read'] * 5), 't8'))

    def test_invalid_values_fall_back_per_key(self):
        bad_values = [0, -3, 1.5, '2', True, False, None, [2], {}]
        for bad in bad_values:
            with self.subTest(bad=bad):
                self.config({'interval_turns': bad, 'max_prompts_without_update': 1})
                self.assertEqual(self.hits(25, session='bad-%r' % (bad,)), [10])
        # A valid sibling key is still applied when another key is invalid.
        self.config({'interval_turns': True, 'work_interval_turns': 'x', 'max_prompts_without_update': 2})
        self.assertEqual(self.hits(40, session='sib'), [10, 20])

    def test_missing_unreadable_and_malformed_file_use_defaults(self):
        path = self.root / self.CONFIG
        self.assertFalse(path.exists())
        self.assertEqual(self.hits(10, session='missing'), [10])
        for name, raw in (('empty', ''), ('broken', '{"interval_turns": 2'), ('list', '[2]'),
                          ('string', '"x"'), ('null', 'null')):
            with self.subTest(name=name):
                self.config(raw, raw=True)
                self.assertEqual(self.hits(10, session=name), [10])
        path.unlink()
        path.mkdir()  # unreadable as a file
        self.assertEqual(self.hits(10, session='dir'), [10])
        path.rmdir()
        path.write_bytes(bytes([255, 254, 0]))
        self.assertEqual(self.hits(10, session='bytes'), [10])

    def test_bom_is_accepted(self):
        path = self.root / self.CONFIG
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(bytes([0xEF, 0xBB, 0xBF]) + json.dumps({'interval_turns': 3}).encode())
        self.assertEqual(self.hits(6), [3, 6])

    def test_extreme_values_do_not_break(self):
        self.config({'interval_turns': 10 ** 30, 'work_interval_turns': 10 ** 30,
                     'max_prompts_without_update': 10 ** 30, 'work_tool_calls': 10 ** 30})
        self.assertEqual(self.hits(30), [])
        self.config({'interval_turns': 1})
        self.assertEqual(self.hits(5, session='one'), [1, 2, 3])

    def test_hook_does_not_stop_on_bad_config(self):
        self.config('{"interval_turns": ', raw=True)
        for env in MODULES:
            self.call(env=env, session='ok-' + env)


class SessionStartPendingTests(Base):
    def start(self, env='claude'):
        out = self.call('SessionStart', env=env, source='startup')
        return json.loads(out)['hookSpecificOutput']['additionalContext'] if out else ''

    def setUp(self):
        super().setUp()
        (self.memory / 'index.md').write_text('index', encoding='utf-8')

    def test_pending_only_for_exact_status_line(self):
        cases = (
            ('a-ok', '- 記録状態：作業中\n', True),
            ('b-half', '- 記録状態:  作業中  \n', True),
            ('c-negated', '- 記録状態：作業中ではない\n', False),
            ('d-both', '- 記録状態：作業中 / 今回分の整理済み\n', False),
            ('e-separate', '記録状態\n作業中\n', False),
            ('f-other', '- 状態: 作業中\n', False),
            ('g-front', '---\n記録状態: 作業中\n---\n', False),
            ('h-done', '- 記録状態：今回分の整理済み\n本文に作業中とある\n', False),
        )
        for name, text, _ in cases:
            self.write_summary(sname(name), text)
        for env in MODULES:
            own, others, incomplete = MODULES[env].pending_records('x')
            self.assertEqual(own, [])
            self.assertFalse(incomplete)
            for name, _, expected in cases:
                self.assertEqual(sname(name) in others, expected, (env, name))

    def test_other_records_are_not_in_the_session_start_context(self):
        self.write_summary(sname('theirs'), ID_LINE + 'sid-2\n- 記録状態：作業中\n')
        for env in MODULES:
            context = self.start(env)
            self.assertNotIn('候補', context)
            self.assertNotIn(sname('theirs'), context)
            self.assertNotIn('他のセッションの記録', context)
            self.assertIn('リポジトリ経験知の索引', context)

    def test_own_record_is_listed_apart_when_the_session_id_matches(self):
        self.write_summary(sname('mine'), ID_LINE + 'sid-1\n- 記録状態：作業中\n')
        self.write_summary(sname('theirs'), ID_LINE + 'sid-2\n- 記録状態：作業中\n')
        for env in MODULES:
            lines = self.start(env).splitlines()
            self.assertEqual([l for l in lines if l.startswith('このセッションの記録: ')], ['このセッションの記録: ' + sname('mine')])
            self.assertNotIn(sname('theirs'), '\n'.join(lines))
            self.assertEqual(MODULES[env].pending_records('sid-1'), ([sname('mine')], [sname('theirs')], False))

    def test_directories_only_newest_first_respects_scan_limit(self):
        for i in range(120):
            self.write_summary(num_name(i), '- 記録状態：作業中\n')
        for i in range(5):
            (self.sessions / ('zz-file-%d.md' % i)).write_text('x', encoding='utf-8')
        with patch.object(MODULES['claude'], 'SCAN_LIMIT', 100):
            context = self.start()
            self.assertNotIn('不完全', context)
            self.assertNotIn('候補', context)
            own, others, incomplete = MODULES['claude'].pending_records('x')
            self.assertEqual(own, [])
            self.assertFalse(incomplete)
            self.assertEqual(others, [num_name(i) for i in range(119, 19, -1)])
            summaries, incomplete = MODULES['claude'].scan_summaries()
            self.assertEqual(len(summaries), 100)
            self.assertFalse(incomplete)
            self.assertEqual(summaries[0][0], num_name(119))
            self.assertEqual(summaries[-1][0], num_name(20))

    def test_files_do_not_consume_limit(self):
        for i in range(150):
            (self.sessions / ('f%03d.md' % i)).write_text('x', encoding='utf-8')
        self.write_summary(sname('one'), '- 記録状態：作業中\n')
        context = self.start()
        self.assertNotIn('不完全です。手動', context)
        self.assertEqual(MODULES['claude'].pending_records('x'), ([], [sname('one')], False))

    def test_nested_and_legacy_folders_are_scanned_newest_first_and_strays_are_not_counted(self):
        for month in range(1, 13):
            directory = self.sessions / '2026' / ('%02d' % month)
            directory.mkdir(parents=True)
            for i in range(10):
                name = sname('n-%d-%d' % (month, i), '2026-%02d-15' % month)
                (directory / name).mkdir()
                (directory / name / 'summary.md').write_text('- 記録状態：作業中\n', encoding='utf-8')
        self.write_summary(sname('legacy', '2026-12-31'), '- 記録状態：作業中\n')  # legacy folder directly under sessions/
        for stray in ('uv.cache', '2026/stray-cache', '2026/13x', 'x-2026-01-01-s-a', '2026-01-01'):
            (self.sessions / stray).mkdir(parents=True, exist_ok=True)
            (self.sessions / stray / 'summary.md').write_text('- 記録状態：作業中\n', encoding='utf-8')
        with patch.object(MODULES['claude'], 'SCAN_LIMIT', 100):
            summaries, incomplete = MODULES['claude'].scan_summaries()
        names = [name for name, _, _ in summaries]
        self.assertEqual(len(names), 100)
        self.assertFalse(incomplete)  # 121 real folders exceed SCAN_LIMIT without triggering incomplete
        self.assertEqual(names[0], sname('legacy', '2026-12-31'))
        self.assertEqual(names, sorted(names, reverse=True))
        self.assertTrue(all(name.startswith('2026-') and '-s-' in name for name in names))
        self.assertEqual(names[-1][:10], '2026-03-15')

    def test_strays_alone_are_not_incomplete(self):
        for stray in ('uv.cache', '2026/stray-cache'):
            (self.sessions / stray).mkdir(parents=True)
        self.write_summary(sname('one'), 'x\n')
        summaries, incomplete = MODULES['claude'].scan_summaries()
        self.assertEqual(len(summaries), 1)
        self.assertFalse(incomplete)

    def test_oversized_and_symlink_are_incomplete(self):
        self.write_summary(sname('big'), 'x' * 65537)
        self.assertIn('不完全', self.start())

    def test_pending_without_index(self):
        (self.memory / 'index.md').unlink()
        self.write_summary(sname('a'), ID_LINE + 'sid-1\n- 記録状態：作業中\n')
        for env in MODULES:
            self.assertIn('このセッションの記録: ' + sname('a'), self.start(env))
        self.assertEqual(self.start(), self.start())
        self.write_summary(sname('a'), '- 記録状態：今回分の整理済み\n')
        self.assertNotIn('このセッションの記録', self.start())  # the index is generated again (empty), so only the pending note is gone


class ConfigTests(unittest.TestCase):
    def test_hook_has_no_session_end_branch(self):
        for env in ('codex', 'claude'):
            self.assertNotIn('SessionEnd', (ROOT / ('.' + env) / 'hooks/memory_context.py').read_text(encoding='utf-8'))

    def test_scan_limit_is_1000(self):
        for env in MODULES:
            with self.subTest(env=env):
                self.assertEqual(MODULES[env].SCAN_LIMIT, 1000)


if __name__ == '__main__':
    unittest.main()
