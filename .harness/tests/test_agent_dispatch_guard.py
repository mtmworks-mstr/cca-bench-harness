import contextlib
import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / '.agents/skills/agent-dispatch/scripts'))
from dispatch_core import guard


class GuardTests(unittest.TestCase):
    def test_probe_features_and_failure(self):
        cases = [
            ('codex', ['codex 1.2.3', 'resume --json --sandbox --output-last-message', '--json']),
            ('claude', ['Claude 1.2.3', '--print --output-format --resume --permission-mode --allowedTools']),
        ]
        for target, outputs in cases:
            with self.subTest(target=target), mock.patch.object(guard, 'protected', return_value=contextlib.nullcontext()), mock.patch.object(guard, '_output', side_effect=outputs):
                self.assertIn('1.2.3', guard.probe(target, 'path', 'digest'))
        with mock.patch.object(guard, 'protected', return_value=contextlib.nullcontext()), mock.patch.object(guard, '_output', side_effect=['codex 1.2.3', 'resume', '']):
            with self.assertRaises(guard.GuardError):
                guard.probe('codex', 'path', 'digest')
        with self.assertRaises(guard.GuardError):
            guard.probe('unknown', 'path', 'digest')

    def test_output_timeout_refused(self):
        import subprocess
        with mock.patch.object(guard.subprocess, 'run', side_effect=subprocess.TimeoutExpired('x', 10)):
            with self.assertRaises(guard.GuardError):
                guard._output(['x'])

    @unittest.skipUnless(os.name == 'nt', 'Windows handle sharing')
    def test_windows_hold_blocks_writes_and_delete(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp).resolve() / 'fixture.exe'
            path.write_bytes(b'fixture')
            digest = hashlib.sha256(b'fixture').hexdigest()
            with guard.protected(str(path), digest):
                with self.assertRaises(OSError):
                    path.write_bytes(b'changed')
                with self.assertRaises(OSError):
                    path.unlink()
                with self.assertRaises(OSError):
                    path.parent.rename(path.parent.with_name(path.parent.name + '-moved'))
            with self.assertRaises(guard.GuardError):
                with guard.protected(str(path), '0' * 64):
                    pass
            wrapper = path.with_suffix('.cmd')
            wrapper.write_bytes(b'fixture')
            with self.assertRaises(guard.GuardError):
                with guard.protected(str(wrapper), digest):
                    pass

    def test_invalid_digest_and_path(self):
        with self.assertRaises(guard.GuardError):
            with guard.protected('relative', '0' * 64):
                pass

    def test_probe_antigravity_success_stderr_help_and_numeric_version(self):
        import subprocess

        help_body = (
            b'Usage of agy.exe:\n'
            b'  --print\n'
            b'  --output-format\n'
            b'  --conversation\n'
            b'  --resume\n'
            b'  --mode\n'
            b'  --sandbox\n'
            b'  --settings\n'
        )
        responses = [
            subprocess.CompletedProcess(['path', '--version'], 0, stdout=b'1.6.1\n', stderr=b''),
            subprocess.CompletedProcess(['path', '--help'], 0, stdout=b'', stderr=help_body),
            subprocess.CompletedProcess(['path', '--version'], 0, stdout=b'', stderr=b'2.0.4\n'),
            subprocess.CompletedProcess(['path', '--help'], 0, stdout=help_body.replace(b'Usage of agy.exe:', b'usage of agy:'), stderr=b''),
        ]
        with mock.patch.object(guard, 'protected', return_value=contextlib.nullcontext()), mock.patch.object(guard.subprocess, 'run', side_effect=responses):
            self.assertEqual(guard.probe('antigravity', 'path', 'digest'), '1.6.1')
            self.assertEqual(guard.probe('antigravity', 'path', 'digest'), '2.0.4')

    def test_probe_antigravity_missing_required_flags(self):
        import subprocess

        flags = ('--print', '--output-format', '--conversation', '--resume', '--mode', '--sandbox', '--settings')
        for missing in flags:
            present = ' '.join(flag for flag in flags if flag != missing)
            responses = [
                subprocess.CompletedProcess(['path', '--version'], 0, stdout=b'1.6.1\n', stderr=b''),
                subprocess.CompletedProcess(
                    ['path', '--help'],
                    0,
                    stdout=b'',
                    stderr=f'Usage of agy.exe:\n{present}\n'.encode('utf-8'),
                ),
            ]
            with self.subTest(missing=missing), mock.patch.object(guard, 'protected', return_value=contextlib.nullcontext()), mock.patch.object(guard.subprocess, 'run', side_effect=responses):
                with self.assertRaises(guard.GuardError):
                    guard.probe('antigravity', 'path', 'digest')

    def test_probe_antigravity_unrelated_binary_rejected(self):
        import subprocess

        all_flags = '--print --output-format --conversation --resume --mode --sandbox --settings'
        cases = [
            [
                subprocess.CompletedProcess(['path', '--version'], 0, stdout=b'unrelated tool\n', stderr=b''),
            ],
            [
                subprocess.CompletedProcess(['path', '--version'], 0, stdout=b'1.0.0\n', stderr=b''),
                subprocess.CompletedProcess(['path', '--help'], 0, stdout=b'', stderr=f'Usage of other.exe:\n{all_flags}\n'.encode('utf-8')),
            ],
        ]
        for responses in cases:
            with self.subTest(responses=responses), mock.patch.object(guard, 'protected', return_value=contextlib.nullcontext()), mock.patch.object(guard.subprocess, 'run', side_effect=responses):
                with self.assertRaises(guard.GuardError):
                    guard.probe('antigravity', 'path', 'digest')

    def test_probe_antigravity_rejects_shebang_and_cmd_wrapper(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            shebang = root / ('agy.exe' if os.name == 'nt' else 'agy')
            shebang.write_bytes(b'#!/bin/sh\necho 1.6.1\n')
            shebang_digest = hashlib.sha256(shebang.read_bytes()).hexdigest()
            posix_patch = contextlib.nullcontext() if os.name == 'nt' else mock.patch.object(guard, '_posix_check')
            with posix_patch:
                with self.assertRaisesRegex(guard.GuardError, 'script wrappers'):
                    guard.probe('antigravity', str(shebang), shebang_digest)
            if os.name == 'nt':
                wrapper = root / 'agy.cmd'
                wrapper.write_bytes(b'@echo off\r\necho 1.6.1\r\n')
                wrapper_digest = hashlib.sha256(wrapper.read_bytes()).hexdigest()
                with self.assertRaisesRegex(guard.GuardError, 'Windows wrappers'):
                    guard.probe('antigravity', str(wrapper), wrapper_digest)


if __name__ == '__main__':
    unittest.main()
