"""Codex commandWindows runs hooks through Windows PowerShell 5.1, which re-decodes native
stdout as the console code page. Hooks must therefore print ASCII-only JSON."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
CONFIG = json.loads((ROOT / '.codex/hooks.json').read_text(encoding='utf-8'))['hooks']


def commands(event, script):
    return [h['commandWindows'] for g in CONFIG[event] for h in g['hooks'] if script in h['commandWindows']]


@unittest.skipUnless(os.name == 'nt' and shutil.which('powershell') and shutil.which('git'),
                     'Windows PowerShell and git required')
class CodexWindowsAsciiTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # Isolated repository: hooks resolve ROOT from their own path, so state never touches the real repo.
        # PowerShell can fail to expand Windows short paths under restricted permissions.
        self.root = Path(tmp.name).resolve() / 'repo with space'
        self.root.mkdir()
        from hook_venv_fixture import prepare_venv
        prepare_venv(self.root)
        shutil.copytree(ROOT / '.codex/hooks', self.root / '.codex/hooks', ignore=shutil.ignore_patterns('__pycache__'))
        for name in ('pyproject.toml', 'uv.lock'):
            shutil.copyfile(ROOT / name, self.root / name)
        config = self.root / '.agents/skills/repository-memory/references/stop-nudge.json'
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps({'interval_turns': 1}), encoding='utf-8')
        memory = self.root / '.repository-state/memory'
        memory.mkdir(parents=True)
        # The Hook builds the index from long-term records with the harness script next to it; enough Japanese records to exceed the cap.
        (self.root / '.harness/scripts').mkdir(parents=True)
        shutil.copyfile(ROOT / '.harness/scripts/harness.py', self.root / '.harness/scripts/harness.py')
        # UserPromptSubmit never builds; it counts the lines of the index that already exists (the next SessionStart replaces it).
        (memory / 'index.md').write_text('- 日本語の項目\n' * 150, encoding='utf-8')
        records = memory / 'long-term'
        records.mkdir()
        for i in range(150):
            (records / ('m-%04d.md' % i)).write_text(
                '---\nschema_version: 2\nid: m-%04d\ncreated_at: 2026-11-21\nrelated_skills: [delegate-review]\ntitle: 日本語の項目%04d\nsummary: %s\n---\n\n- 状態：有効\n'
                % (i, i, 'あ' * 50), encoding='utf-8')
        subprocess.run(['git', 'init', '-q', str(self.root)], check=True)
        self.env = {**os.environ, 'PYTHONPATH': prepare_venv.purelib}

    def run_hook(self, command, payload):
        result = subprocess.run(['powershell', '-NoProfile', '-Command', command], cwd=self.root,
                                input=json.dumps(payload).encode(), capture_output=True, env=self.env, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
        self.assertTrue(result.stdout.isascii(), result.stdout[:200])
        text = result.stdout.decode('ascii')
        self.assertNotIn('�', text)
        return json.loads(text)

    def test_session_start_index(self):
        for command in commands('SessionStart', 'memory_context.py'):
            output = self.run_hook(command, {'hook_event_name': 'SessionStart', 'source': 'startup', 'session_id': 'ascii-s'})
            context = output['hookSpecificOutput']['additionalContext']
            self.assertIn('リポジトリの経験知索引です', context)
            self.assertIn('作業で使う Skill のファイルを読んでください', context)  # index exceeds the 10000-character cap
            self.assertIn('- delegate-review（150件）', context)

    def test_stop_block_reason(self):
        for command in commands('Stop', 'memory_context.py'):
            output = self.run_hook(command, {'hook_event_name': 'Stop', 'session_id': 'ascii-stop'})
            self.assertEqual(output['decision'], 'block')
            self.assertIn('経験知の記録の確認です', output['reason'])
            self.assertIn('実際のセッションID：ascii-stop', output['reason'])

    def test_user_prompt_submit_japanese_outputs(self):
        payload = {'hook_event_name': 'UserPromptSubmit', 'session_id': 'ascii-u'}
        found = 0
        for command in commands('UserPromptSubmit', 'subagent_history.py'):
            output = self.run_hook(command, payload)
            self.assertIn('報告だけでは判断できない場合に、履歴一覧を確認してください', output['hookSpecificOutput']['additionalContext'])
            found += 1
        for command in commands('UserPromptSubmit', 'memory_context.py'):
            output = self.run_hook(command, payload)
            self.assertIn('経験知の索引が100行以上です', output['hookSpecificOutput']['additionalContext'])
            found += 1
        for command in commands('UserPromptSubmit', 'compact_plus.py'):
            self.run_hook(command, payload)  # may be {}; must still be ASCII JSON
            found += 1
        self.assertEqual(found, 3)

    def test_subagent_stop_is_ascii_json(self):
        for command in commands('SubagentStop', 'subagent_history.py'):
            self.assertIsInstance(self.run_hook(command, {'hook_event_name': 'SubagentStop', 'session_id': 'ascii-x'}), dict)


if __name__ == '__main__':
    unittest.main()
