import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = {env: ROOT / ('.' + env) / 'hooks/memory_context.py' for env in ('codex', 'claude')}
MODULES = {}
for env, script in SCRIPTS.items():
    spec = importlib.util.spec_from_file_location('memory_context_' + env, script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    MODULES[env] = module
SCRIPT = SCRIPTS['codex']
m = MODULES['codex']

def decoded_size(out):
    """Length of the output as unescaped JSON; the cap counts decoded text, not backslash-u escapes."""
    return len(json.dumps(json.loads(out), ensure_ascii=False))


class MemoryContextTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.index = self.root / 'index.md'
        self.state = self.root / 'state'
        self.patches = [patch.object(module, name, value) for module in MODULES.values() for name, value in (('ROOT', self.root), ('INDEX', self.index), ('STATE', self.state))]
        for p in self.patches:
            p.start(); self.addCleanup(p.stop)

    def call(self, event, source=None, session='s', env='codex', **extra):
        payload = {'hook_event_name': event, 'session_id': session, **extra}
        if source: payload['source'] = source
        out = io.StringIO()
        module = MODULES[env]
        with patch.object(m.sys, 'argv', ['script']), patch.object(m.sys, 'stdin', io.StringIO(json.dumps(payload))), patch('sys.stdout', out):
            module.main()
        return out.getvalue()

    def put_pending(self, names, ids):
        base = self.root / '.repository-state/memory/sessions/2026/11'
        for name, extra in zip(names, ids):
            (base / name).mkdir(parents=True)
            (base / name / 'summary.md').write_text('- 記録状態：作業中\n' + extra, encoding='utf-8')

    def test_pending_text_has_only_own_group_and_incomplete_line(self):
        names = [f"2026-11-2{i}-s-00000000-0000-4000-8000-00000000000{i}" for i in (1, 2)]
        for module in MODULES.values():
            for own in ([], names):
                for incomplete in (False, True):
                    result = module.pending_text(own, incomplete)
                    self.assertNotIn('候補:', result)
                    self.assertNotIn('他のセッションの記録', result)
                    self.assertEqual('このセッションの記録:' in result, bool(own))
                    self.assertEqual('不完全' in result, incomplete)

    def test_others_only_gives_empty_notice_but_records_are_detected(self):
        names = [f"2026-11-2{i}-s-00000000-0000-4000-8000-00000000000{i}" for i in (1, 2)]
        self.put_pending(names, ('- 実際のセッションID：different\n', ''))
        for module in MODULES.values():
            self.assertEqual(module.pending_records('x'), ([], names[::-1], False))
            self.assertEqual(module.pending_context('x'), '')

    def test_own_and_other_records_are_separated_by_exact_session_id(self):
        names = [f"2026-11-2{i}-s-00000000-0000-4000-8000-00000000000{i}" for i in (1, 2, 3)]
        self.put_pending(names, ('- 実際のセッションID：mine\n', '- 実際のセッションID：mine-2\n', ''))
        base = self.root / '.repository-state/memory/sessions/2026/11'
        done = base / '2026-11-29-s-00000000-0000-4000-8000-000000000009'
        done.mkdir()
        (done / 'summary.md').write_text('- 記録状態：今回分の整理済み\n- 実際のセッションID：mine\n', encoding='utf-8')
        for module in MODULES.values():
            self.assertEqual(module.pending_records('mine'), ([names[0]], [names[2], names[1]], False))
            # Only an exact match counts as the session's own record.
            self.assertEqual(module.pending_records('min'), ([], [names[2], names[1], names[0]], False))
            # Without a session id, or with an empty one, every record is another session's.
            for session in (None, ''):
                self.assertEqual(module.pending_records(session), ([], sorted(names, reverse=True), False))
                self.assertEqual(module.pending_context(session), '')
            text = module.pending_context('mine')
            lines = text.splitlines()
            self.assertEqual([l for l in lines if l.startswith('このセッションの記録: ')], ['このセッションの記録: ' + names[0]])
            self.assertIn('現行の指示と権限（保存の禁止など）を確かめてから', text)
            self.assertIn('「再開と作業中の記録の復旧」', text)
            for other in names[1:]:
                self.assertNotIn(other, text)
            self.assertNotIn('候補', text)

    def test_pending_text_lists_at_most_ten_names_of_own_group(self):
        names = ['2026-11-20-s-%08x-0000-4000-8000-000000000000' % i for i in range(12)]
        for module in MODULES.values():
            lines = module.pending_text(names, False).splitlines()
            line = [l for l in lines if l.startswith('このセッションの記録: ')]
            self.assertEqual(len(line), 1)
            self.assertEqual(line[0].count('-s-'), 10)
            self.assertTrue(line[0].endswith(' 他'))

    def test_start_events_and_missing(self):
        for env in MODULES:
            self.assertEqual(self.call('SessionStart', 'startup', env=env), '')
        self.index.write_text('entry', encoding='utf-8')
        for env in MODULES:
            for source in ('startup', 'resume', 'clear', 'compact', 'fork'):
                self.assertIn('entry', self.call('SessionStart', source, env=env))
            self.assertIn('entry', self.call('SubagentStart', env=env))

    def test_overflow_counts_serialized_output(self):
        self.index.write_text('"\\\n' * 10000, encoding='utf-8')
        for env in MODULES:
            out = self.call('SubagentStart', env=env)
            decoded = json.loads(out)['hookSpecificOutput']['additionalContext']
            self.assertLess(decoded_size(out), 10000)
            self.assertEqual(out.isascii(), env == 'codex')
            self.assertIn('作業で使う Skill のファイルを読んでください', decoded)

    def test_codex_output_is_ascii_without_extra_truncation(self):
        self.index.write_text('日本語の項目\n' * 800, encoding='utf-8')
        sizes = {}
        for env in MODULES:
            out = self.call('SubagentStart', env=env)
            self.assertEqual(out.isascii(), env == 'codex')
            sizes[env] = json.loads(out)['hookSpecificOutput']['additionalContext']
        self.assertEqual(sizes['codex'], sizes['claude'])
        self.assertGreater(sizes['codex'].count('日本語の項目'), 700)

    def test_environment_implementations_match(self):
        codex = SCRIPTS['codex'].read_text(encoding='utf-8').replace("ENVIRONMENT = 'codex'", "ENVIRONMENT = 'ENV'")
        claude = SCRIPTS['claude'].read_text(encoding='utf-8').replace("ENVIRONMENT = 'claude'", "ENVIRONMENT = 'ENV'")
        self.assertEqual(codex, claude)

    def test_threshold_resume_clear_fork_and_subagent(self):
        self.index.write_text('line\n' * 99, encoding='utf-8')
        self.assertEqual(self.call('UserPromptSubmit'), '')
        self.index.write_text('line\n' * 100, encoding='utf-8')
        self.assertEqual(self.call('UserPromptSubmit', agent_id='sub'), '')
        self.assertTrue(self.call('UserPromptSubmit'))
        self.call('SessionStart', 'resume')
        self.assertEqual(self.call('UserPromptSubmit'), '')
        self.assertTrue(self.call('UserPromptSubmit', session='other'))
        self.assertTrue(self.call('UserPromptSubmit', env='claude'))
        for source in ('clear', 'fork'):
            self.call('SessionStart', source)
            self.assertTrue(self.call('UserPromptSubmit'))

    def test_state_failure_and_missing_index_are_silent(self):
        self.index.write_text('line\n' * 100, encoding='utf-8')
        self.state.write_text('not a directory', encoding='utf-8')
        with self.assertRaises(OSError):
            self.call('UserPromptSubmit')
        self.index.unlink()
        self.assertEqual(self.call('UserPromptSubmit'), '')

    def test_configured_commands_from_nested_and_foreign_cwd(self):
        """Registered commands run against a temporary repository, never the real one."""
        import os, shutil, subprocess
        from test_claude_pretool_guard import find_bash
        bash = find_bash()
        if not bash or not shutil.which('git'):
            self.skipTest('bash and git required')
        event = json.dumps({'hook_event_name': 'SessionStart', 'source': 'startup', 'session_id': 'test'}).encode()
        with tempfile.TemporaryDirectory() as temp:
            # Normalize Windows short paths before passing fixture paths to child shells.
            temp_root = Path(temp).resolve()
            root = temp_root / 'repo with space'
            for env_name in ('codex', 'claude'):
                (root / ('.' + env_name) / 'hooks').mkdir(parents=True)
                shutil.copy2(SCRIPTS[env_name], root / ('.' + env_name) / 'hooks/memory_context.py')
            from hook_venv_fixture import prepare_venv
            prepare_venv(root)
            for name in ('pyproject.toml', 'uv.lock'):
                shutil.copy2(ROOT / name, root / name)
            (root / '.harness').mkdir()
            (root / '.repository-state/memory/sessions').mkdir(parents=True)
            (root / '.repository-state/memory/index.md').write_text('fixture entry', encoding='utf-8')
            subprocess.run(['git', 'init', '-q', str(root)], check=True)
            foreign = temp_root / 'foreign'
            foreign.mkdir()
            subprocess.run(['git', 'init', '-q', str(foreign)], check=True)
            stubdir = temp_root / 'stubs'
            stubdir.mkdir()
            marker = temp_root / 'uv-called'
            (stubdir / 'uv.cmd').write_text('@echo called > "%UV_MARKER%"\r\n@exit /b 99\r\n', encoding='ascii')
            env = {**os.environ, 'PATH': str(stubdir) + os.pathsep + os.environ['PATH'],
                   'UV_MARKER': str(marker), 'CLAUDE_PROJECT_DIR': str(root), 'PYTHONUTF8': '1',
                   'PYTHONPATH': prepare_venv.purelib, 'VIRTUAL_ENV': str(foreign)}

            def run(command, cwd, run_env=env, powershell=False):
                argv = ['powershell', '-NoProfile', '-Command', command] if powershell else [bash, '-c', command]
                result = subprocess.run(argv, cwd=cwd, input=event, capture_output=True, env=run_env)
                self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
                context = json.loads(result.stdout.decode('utf-8-sig'))['hookSpecificOutput']['additionalContext']
                self.assertIn('fixture entry', context)

            for runtime in ('codex', 'claude'):
                config = ROOT / ('.codex/hooks.json' if runtime == 'codex' else '.claude/settings.json')
                hooks = json.loads(config.read_text(encoding='utf-8'))['hooks']['SessionStart']
                hook = next(h for g in hooks for h in g['hooks'] if 'memory_context.py' in h['command'])
                for cwd in ([root / '.harness'] if runtime == 'codex' else [root / '.harness', foreign]):
                    if runtime != 'codex' or os.name != 'nt':
                        run(hook['command'], cwd)
                if runtime == 'claude':
                    for project_dir in (root / '.harness', root / 'missing'):
                        run(hook['command'], root / '.harness', {**env, 'CLAUDE_PROJECT_DIR': str(project_dir)})
                elif os.name == 'nt':
                    run(hook['commandWindows'], root / '.harness', powershell=True)
                    python = root / '.venv/Scripts/python.exe'
                    python.rename(python.with_name('missing.exe'))
                    try:
                        result = subprocess.run(['powershell', '-NoProfile', '-Command', hook['commandWindows']],
                                                cwd=root / '.harness', input=event, capture_output=True, env=env)
                        self.assertNotEqual(result.returncode, 0)
                        self.assertTrue(result.stderr)
                    finally:
                        python.with_name('missing.exe').rename(python)
            self.assertFalse(marker.exists())
            self.assertEqual(list(temp_root.rglob('uv.cache')), [])

    def test_posix_command_selection_and_missing_python(self):
        """Exercise POSIX command selection with shell stubs on any host with bash."""
        import os, shutil, subprocess
        from test_claude_pretool_guard import find_bash
        bash = find_bash()
        if not bash or not shutil.which('git'):
            self.skipTest('bash and git required')
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            root = base / 'repo with space'
            root.mkdir()
            subprocess.run(['git', 'init', '-q', str(root)], check=True)
            nested = root / 'nested'
            nested.mkdir()
            stubdir = base / 'stubs'
            stubdir.mkdir()
            marker = base / 'uv-called'
            uv = stubdir / 'uv'
            uv.write_text('#!/bin/sh\nprintf called > "$UV_MARKER"\nexit 99\n', encoding='utf-8')
            uv.chmod(0o755)
            bash_env = base / 'bash-env'
            bash_env.write_text('uname() { echo Linux; }\n', encoding='utf-8')
            python = root / '.venv/bin/python'
            python.parent.mkdir(parents=True)
            python.write_text('#!/bin/sh\nprintf "%s\\n" "$0" "$@"\n', encoding='utf-8')
            python.chmod(0o755)
            env = {**os.environ, 'PATH': str(stubdir) + os.pathsep + os.environ['PATH'],
                   'UV_MARKER': str(marker), 'VIRTUAL_ENV': str(base / 'foreign'),
                   'BASH_ENV': str(bash_env)}
            env.pop('CLAUDE_PROJECT_DIR', None)
            for runtime in ('codex', 'claude'):
                config = ROOT / ('.codex/hooks.json' if runtime == 'codex' else '.claude/settings.json')
                hooks = json.loads(config.read_text(encoding='utf-8'))['hooks']['PreCompact']
                command = next(h['command'] for g in hooks for h in g['hooks'] if 'compact_plus.py' in h['command'])
                result = subprocess.run([bash, '-c', command], cwd=nested, env=env, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                lines = result.stdout.splitlines()
                self.assertTrue(lines[0].endswith('/.venv/bin/python'), lines)
                self.assertEqual(lines[1:3], ['-X', 'utf8'])
                self.assertTrue(lines[3].endswith('/.' + runtime + '/hooks/compact_plus.py'), lines)
                self.assertEqual(lines[4:], ['pre-compact'])
                python.rename(python.with_name('missing'))
                try:
                    missing = subprocess.run([bash, '-c', command], cwd=nested, env=env, capture_output=True, text=True)
                    self.assertNotEqual(missing.returncode, 0)
                    self.assertTrue(missing.stderr)
                finally:
                    python.with_name('missing').rename(python)
            self.assertFalse(marker.exists())
            self.assertEqual(list(base.rglob('uv.cache')), [])

    def test_count_lines_boundaries(self):
        for module in MODULES.values():
            c = module.count_lines
            self.assertEqual(c(''), 0)
            self.assertEqual(c('a'), 1)
            self.assertEqual(c('a\n'), 1)
            self.assertEqual(c('line\n' * 99), 99)
            self.assertEqual(c('line\n' * 100), 100)
            self.assertEqual(c('line\n' * 99 + 'last'), 100)
            self.assertEqual(c('a b c\x0bd\re'), 1)

    def test_threshold_uses_lf_lines_and_boundaries(self):
        self.index.write_text('x ' * 200, encoding='utf-8')
        for env in MODULES:
            self.assertEqual(self.call('UserPromptSubmit', env=env), '')
        self.index.write_text('line\n' * 99, encoding='utf-8')
        for env in MODULES:
            self.assertEqual(self.call('UserPromptSubmit', env=env), '')
        self.assertFalse(self.state.exists())
        self.index.write_text('line\n' * 99 + 'last', encoding='utf-8')
        for env in MODULES:
            self.assertTrue(self.call('UserPromptSubmit', session='no-final-newline', env=env))

    def test_state_written_before_output(self):
        self.index.write_text('line\n' * 100, encoding='utf-8')
        for env, module in MODULES.items():
            seen = []
            class Out(io.StringIO):
                def write(self_, text):
                    seen.append(len(list((self.state / env).glob('*.json'))))
                    return super().write(text)
            payload = json.dumps({'hook_event_name': 'UserPromptSubmit', 'session_id': 'order-' + env})
            with patch.object(m.sys, 'stdin', io.StringIO(payload)), patch('sys.stdout', Out()):
                module.main()
            self.assertTrue(seen and all(count == 1 for count in seen), seen)

    def test_state_write_failure_emits_nothing(self):
        self.index.write_text('line\n' * 100, encoding='utf-8')
        for env, module in MODULES.items():
            out = io.StringIO()
            payload = json.dumps({'hook_event_name': 'UserPromptSubmit', 'session_id': 'fail-' + env})
            with patch.object(m.sys, 'stdin', io.StringIO(payload)), patch('sys.stdout', out), patch.object(module.os, 'replace', side_effect=OSError('x')):
                with self.assertRaises(OSError):
                    module.main()
            self.assertEqual(out.getvalue(), '')

    def test_lock_is_released_after_use(self):
        import subprocess, sys
        for env, module in MODULES.items():
            self.state.mkdir(exist_ok=True)
            lock = self.state / (env + '.lock')
            with module.lock_file(lock):
                pass
            code = ('import importlib.util,sys,pathlib\n'
                    'spec=importlib.util.spec_from_file_location("m",sys.argv[1]);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)\n'
                    'with m.lock_file(pathlib.Path(sys.argv[2])): print("locked")')
            result = subprocess.run([sys.executable, '-X', 'utf8', '-c', code, str(SCRIPTS[env]), str(lock)], capture_output=True, text=True, timeout=20)
            self.assertEqual(result.stdout.strip(), 'locked', result.stderr)

    def test_overflow_never_injects_a_partial_index(self):
        lines = ['entry-%04d' % i for i in range(2000)]
        for text in ('\n'.join(lines) + '\n', '\n'.join(lines)):
            self.index.write_text(text, encoding='utf-8')
            for env in MODULES:
                out = self.call('SessionStart', 'startup', env=env)
                self.assertLess(decoded_size(out), 10000)
                context = json.loads(out)['hookSpecificOutput']['additionalContext']
                self.assertIn('作業で使う Skill のファイルを読んでください', context)
                self.assertNotIn('entry-', context)

    def test_overflow_without_newline_is_not_cut(self):
        self.index.write_text('x' * 20000, encoding='utf-8')
        out = self.call('SubagentStart')
        self.assertLess(decoded_size(out), 10000)
        context = json.loads(out)['hookSpecificOutput']['additionalContext']
        self.assertIn('作業で使う Skill のファイルを読んでください', context)
        self.assertNotIn('xxxx', context)

    def test_clear_fork_without_state_creates_nothing(self):
        self.index.write_text('line\n', encoding='utf-8')
        for env in MODULES:
            for source in ('clear', 'fork'):
                self.call('SessionStart', source, env=env)
        self.assertFalse(self.state.exists())

    def test_clear_removes_existing_state_files(self):
        self.index.write_text('line\n' * 100, encoding='utf-8')
        self.assertTrue(self.call('UserPromptSubmit'))
        self.call('Stop')
        files = lambda: sorted(p.name for p in (self.state / 'codex').glob('*.json'))
        self.assertEqual(len(files()), 2)
        self.call('SessionStart', 'clear')
        self.assertEqual(files(), [])

    def test_parallel_state_lock(self):
        import subprocess, sys
        self.index.write_text('line\n' * 100, encoding='utf-8')
        code = '''import importlib.util,sys,io,json\nspec=importlib.util.spec_from_file_location("m",sys.argv[1]);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)\nm.INDEX=__import__("pathlib").Path(sys.argv[2]);m.STATE=__import__("pathlib").Path(sys.argv[3]);sys.argv=["script","codex"];sys.stdin=io.StringIO(json.dumps({"hook_event_name":"UserPromptSubmit","session_id":"s"}));m.main()'''
        def run(_):
            return subprocess.run([sys.executable, '-X', 'utf8', '-c', code, str(SCRIPT), str(self.index), str(self.state)], capture_output=True, text=True, encoding='utf-8', check=True).stdout
        with ThreadPoolExecutor(max_workers=8) as pool:
            outputs = list(pool.map(run, range(8)))
        self.assertEqual(sum(bool(s) for s in outputs), 1)


def record(title, state='有効', skills='[]', summary=''):
    return ('---\nschema_version: 2\nid: m-x\ncreated_at: 2026-11-21\nrelated_skills: %s\ntitle: %s\nsummary: %s\n---\n\n# %s\n\n- 状態：%s\n'
            % (skills, title, summary, title, state))


def session_name(i):
    return '2026-11-21-s-%08x-0000-4000-8000-000000000000' % i


def wire_size(event, text):
    return len(json.dumps({'hookSpecificOutput': {'hookEventName': event, 'additionalContext': text}}, ensure_ascii=False)) + 2


class MemoryHookGenerationTests(unittest.TestCase):
    """SessionStart and SubagentStart build the index; UserPromptSubmit never does. ROOT, INDEX and STATE all point to one temporary tree."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.memory = self.root / '.repository-state/memory'
        self.state = self.root / '.repository-state/memory-context'
        for module in MODULES.values():
            for name, value in (('ROOT', self.root), ('INDEX', self.memory / 'index.md'), ('STATE', self.state)):
                p = patch.object(module, name, value)
                p.start(); self.addCleanup(p.stop)

    def put(self, name, text):
        path = self.memory / 'long-term' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')

    def output(self, event='SessionStart', env='codex', **extra):
        payload = {'hook_event_name': event, 'session_id': 's', **extra}
        if event == 'SessionStart':
            payload.setdefault('source', 'startup')
        out = io.StringIO()
        with patch('sys.stdin', io.StringIO(json.dumps(payload))), patch('sys.stdout', out):
            MODULES[env].main()
        return out.getvalue()

    def context(self, event='SessionStart', env='codex', **extra):
        text = self.output(event, env, **extra)
        return json.loads(text)['hookSpecificOutput']['additionalContext'] if text else ''

    def drop_generated(self):
        for name in ('index.md', 'MEMORY.md', '.build-state.json'):
            (self.memory / name).unlink(missing_ok=True)

    def test_start_events_build_and_prompt_submit_does_not(self):
        self.put('a.md', record('題名A', skills='[delegate-review]'))
        for env in MODULES:
            self.assertEqual(self.output('UserPromptSubmit', env), '')
        self.assertFalse((self.memory / 'index.md').exists())
        for env, event in (('codex', 'SessionStart'), ('claude', 'SubagentStart')):
            self.drop_generated()
            self.assertIn('[題名A](long-term/a.md)', self.context(event, env))
            self.assertTrue((self.memory / 'index.md').is_file())
            self.assertTrue((self.memory / 'index/delegate-review.md').is_file())

    def test_edit_after_first_build_is_picked_up_at_the_next_start(self):
        self.put('a.md', record('題名A'))
        self.assertIn('題名A', self.context())
        self.put('b.md', record('題名B'))
        self.assertNotIn('題名B', (self.memory / 'index.md').read_text(encoding='utf-8'))
        self.assertIn('題名B', self.context('SubagentStart'))

    def test_subagent_start_without_generated_files_hides_reflected_records(self):
        self.put('a.md', record('有効な記録'))
        self.put('r.md', record('反映済みの記録', state='反映済み。確認・更新日：2026-11-21') + '- 反映先：[x](../../../x.md)\n')
        for env in MODULES:
            self.drop_generated()
            context = self.context('SubagentStart', env)
            self.assertIn('有効な記録', context)
            self.assertNotIn('反映済みの記録', context)

    def test_whole_index_is_injected_under_the_limit_whatever_the_candidates(self):
        for i in range(101):
            path = self.memory / 'sessions/2026/11' / session_name(i)
            path.mkdir(parents=True)
            (path / 'summary.md').write_text('- 記録状態：作業中\n', encoding='utf-8')
        self.put('a.md', record('題名A', skills='[delegate-review]', summary='あ' * 50))
        for env in MODULES:
            start = self.context('SessionStart', env)
            sub = self.context('SubagentStart', env)
            index = (self.memory / 'index.md').read_text(encoding='utf-8')
            self.assertTrue(start.endswith(index) and sub.endswith(index))
            self.assertIn('不完全', start)
            self.assertNotIn('候補', start)
            self.assertNotIn(session_name(100), start)
            self.assertLess(wire_size('SessionStart', start), 10000)

    def test_limit_is_judged_on_the_index_alone_and_total_stays_under_10000(self):
        # The memory folder has no long-term/ records here, but build still runs; keep INDEX as written by patching the loader.
        self.memory.mkdir(parents=True)
        for i in range(101):
            path = self.memory / 'sessions' / session_name(i)
            path.mkdir(parents=True)
            (path / 'summary.md').write_text('- 記録状態：作業中\n', encoding='utf-8')

        class Stub:
            memory_ensure = staticmethod(lambda root: 'fresh')
            memory_overflow_text = staticmethod(lambda index, budget: 'OVERFLOW')

        for env, module in MODULES.items():
            budget = module.prefix_budget()
            for size, whole in ((budget - 1, True), (budget, False)):
                (self.memory / 'index.md').write_text('x' * size, encoding='utf-8')
                with patch.object(module, 'load_harness', return_value=Stub):
                    for event in ('SessionStart', 'SubagentStart'):
                        context = self.context(event, env)
                        self.assertEqual(whole, ('x' * size) in context, (env, event, size))
                        self.assertEqual(not whole, 'OVERFLOW' in context)
                        self.assertLess(wire_size(event, context), 10000)

    def test_over_the_limit_injects_the_skill_table_and_skill_less_records(self):
        for i in range(100):
            self.put('s%02d.md' % i, record('Skill付き題名%02d' % i, skills='[delegate-implement]' if i % 2 else '[yeet]', summary='い' * 50))
        for i in range(12):
            self.put('f%02d.md' % i, record('関連なし題名%02d' % i))
        for env in MODULES:
            context = self.context('SessionStart', env)
            self.assertNotIn('Skill付き題名', context)
            self.assertIn('- delegate-implement（50件）: .repository-state/memory/index/delegate-implement.md', context)
            self.assertIn('- yeet（50件）: .repository-state/memory/index/yeet.md', context)
            self.assertIn('作業で使う Skill のファイルを読んでください', context)
            self.assertEqual(12, context.count('](long-term/f'))
            self.assertLess(wire_size('SessionStart', context), 10000)
            self.assertTrue((self.memory / 'index/yeet.md').is_file())

    def test_build_failure_uses_the_existing_generated_files(self):
        self.put('a.md', record('古い題名'))
        self.assertIn('古い題名', self.context())
        self.put('b.md', record('新しい題名'))
        for env in MODULES:
            with patch('os.replace', side_effect=PermissionError('read by another process')):
                context = self.context('SubagentStart', env)
            self.assertIn('古い題名', context)
            self.assertNotIn('新しい題名', context)
            self.assertIn('前回の生成物', context)

    def test_build_failure_without_generated_files_lists_active_records_and_guides(self):
        self.put('a.md', record('有効な記録'))
        self.put('v.md', record('見直し必要の記録', state='見直し必要'))
        self.put('r.md', record('反映済みの記録', state='反映済み。確認・更新日：2026-11-21'))
        self.put('x.md', record('失効の記録', state='失効'))
        for env in MODULES:
            with patch('os.replace', side_effect=PermissionError('locked')):
                context = self.context('SubagentStart', env)
            self.assertIn('[有効な記録](long-term/a.md)', context)
            self.assertIn('[見直し必要の記録](long-term/v.md)', context)
            self.assertNotIn('反映済みの記録', context)
            self.assertNotIn('失効の記録', context)
            self.assertIn('harness.py memory build', context)
            self.assertIn('PermissionError', context)
            self.assertFalse((self.memory / 'index.md').exists())

    def test_unreadable_harness_falls_back_to_what_exists(self):
        self.put('a.md', record('有効な記録'))
        for env, module in MODULES.items():
            with patch.object(module, 'HARNESS', self.root / 'missing.py'):
                context = self.context('SubagentStart', env)
            self.assertIn('harness.py memory build', context)
            self.assertNotIn('有効な記録', context)
        self.context()
        for env, module in MODULES.items():
            with patch.object(module, 'HARNESS', self.root / 'missing.py'):
                self.assertIn('前回の生成物', self.context('SubagentStart', env))

    def test_no_memory_folder_stays_silent(self):
        for env in MODULES:
            self.assertEqual('', self.output('SessionStart', env))
            self.assertEqual('', self.output('SubagentStart', env))
        self.assertFalse(self.memory.exists())

    def test_fallback_list_is_capped_under_the_limit(self):
        for i in range(400):
            self.put('m-%06d.md' % i, record('とても長い題名のための記録%06d' % i))
        for env in MODULES:
            with patch('os.replace', side_effect=PermissionError('locked')):
                context = self.context('SubagentStart', env)
            self.assertIn('直接たどってください', context)
            self.assertLess(wire_size('SubagentStart', context), 10000)

    def test_real_delivery_builds_from_a_clean_repository(self):
        import shutil, subprocess, sys
        for env_name in MODULES:
            with tempfile.TemporaryDirectory() as temp:
                repo = Path(temp) / 'repo'
                (repo / ('.' + env_name) / 'hooks').mkdir(parents=True)
                (repo / '.harness/scripts').mkdir(parents=True)
                shutil.copy2(SCRIPTS[env_name], repo / ('.' + env_name) / 'hooks/memory_context.py')
                shutil.copy2(ROOT / '.harness/scripts/harness.py', repo / '.harness/scripts/harness.py')
                record_path = repo / '.repository-state/memory/long-term/a.md'
                record_path.parent.mkdir(parents=True)
                record_path.write_text(record('配送の確認'), encoding='utf-8')
                for event in ('SessionStart', 'SubagentStart'):
                    for name in ('index.md', 'MEMORY.md', '.build-state.json'):
                        (repo / '.repository-state/memory' / name).unlink(missing_ok=True)
                    payload = json.dumps({'hook_event_name': event, 'session_id': 'd', 'source': 'startup'}).encode()
                    result = subprocess.run([sys.executable, '-X', 'utf8', str(repo / ('.' + env_name) / 'hooks/memory_context.py')], input=payload, capture_output=True, cwd=temp, timeout=60)
                    self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
                    context = json.loads(result.stdout.decode('utf-8'))['hookSpecificOutput']['additionalContext']
                    self.assertIn('[配送の確認](long-term/a.md)', context, (env_name, event))
                    self.assertTrue((repo / '.repository-state/memory/index.md').is_file())


if __name__ == '__main__': unittest.main()
