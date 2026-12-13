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


if __name__ == '__main__':
    unittest.main()
