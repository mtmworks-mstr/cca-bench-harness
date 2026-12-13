import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock


MODULE = Path(__file__).resolve().parents[2] / '.agents/skills/agent-dispatch/scripts/dispatch_core/discovery.py'
spec = importlib.util.spec_from_file_location('dispatch_discovery', MODULE)
discovery = importlib.util.module_from_spec(spec)
spec.loader.exec_module(discovery)


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.home = self.root / 'home'
        self.home.mkdir()
        self.env = mock.patch.dict(os.environ, {'PATH': ''}, clear=True)
        self.env.start()
        self.home_patch = mock.patch.object(discovery.Path, 'home', return_value=self.home)
        self.home_patch.start()
        self.proc = mock.patch.object(discovery, '_running_paths', return_value=set())
        self.proc.start()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(self.env.stop)
        self.addCleanup(self.home_patch.stop)
        self.addCleanup(self.proc.stop)

    def extension(self, version):
        folder = self.home / '.vscode/extensions' / ('vendor-' + version)
        folder.mkdir(parents=True)
        (folder / 'package.json').write_text(json.dumps({'publisher': 'OpenAI', 'name': 'chatgpt', 'version': version}), encoding='utf-8')
        exe = folder / 'bin/platform' / ('codex.exe' if os.name == 'nt' else 'codex')
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b'fixture')
        return exe

    def test_extension_version_set_invalidates_old_id(self):
        first = self.extension('1.0.0')
        before, errors = discovery.discover('codex', self.root)
        self.assertFalse(errors)
        old = next(c for c in before if c['path'] == str(first))
        self.extension('2.0.0-rc.1')
        after, errors = discovery.discover('codex', self.root)
        self.assertFalse(errors)
        changed = next(c for c in after if c['path'] == str(first))
        self.assertNotEqual(old['id'], changed['id'])
        self.assertEqual(len(changed['extensions']), 2)
        self.assertTrue(changed['recommended'])
        self.assertEqual(changed['version_status'], 'older')
        self.assertEqual(len(changed['id']), 64)

    def test_config_env_and_path_are_deduplicated(self):
        exe = self.home / '.local/bin' / ('claude.exe' if os.name == 'nt' else 'claude')
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b'test')
        config = self.root / '.repository-state/skills/agent-dispatch/agents.json'
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps({'claude': {'executable': str(exe)}}), encoding='utf-8')
        os.environ['AGENT_DISPATCH_CLAUDE'] = str(exe)
        os.environ['PATH'] = str(exe.parent)
        found, errors = discovery.discover('claude', self.root)
        self.assertFalse(errors)
        self.assertEqual(len(found), 1)
        self.assertEqual(set(found[0]['sources']), {'agents.json', 'AGENT_DISPATCH_CLAUDE', 'PATH', 'standard'})
        os.environ.pop('AGENT_DISPATCH_CLAUDE')
        again, _ = discovery.discover('claude', self.root)
        self.assertEqual(found[0]['id'], again[0]['id'])
        exe.write_bytes(b'changed')
        changed, _ = discovery.discover('claude', self.root)
        self.assertNotEqual(found[0]['id'], changed[0]['id'])

    def test_empty_and_invalid_config(self):
        config = self.root / '.repository-state/skills/agent-dispatch/agents.json'
        config.parent.mkdir(parents=True)
        config.write_text('{', encoding='utf-8')
        found, errors = discovery.discover('claude', self.root)
        self.assertEqual(found, [])
        self.assertTrue(any('agents.json' in x for x in errors))

    def test_semver_and_source_independent_extension_id(self):
        first = self.extension('1.0.0-rc.1')
        stable = self.extension('1.0.0')
        found, _ = discovery.discover('codex', self.root)
        old = next(c for c in found if c['path'] == str(first))
        self.assertFalse(old['recommended'])
        self.assertTrue(next(c for c in found if c['path'] == str(stable))['recommended'])
        os.environ['AGENT_DISPATCH_CODEX'] = str(first)
        again, _ = discovery.discover('codex', self.root)
        self.assertEqual(old['id'], next(c for c in again if c['path'] == str(first))['id'])
        stable.unlink()
        (stable.parents[2] / 'package.json').unlink()
        removed, _ = discovery.discover('codex', self.root)
        self.assertNotEqual(old['id'], next(c for c in removed if c['path'] == str(first))['id'])

    def test_process_status_does_not_change_identity(self):
        exe = self.extension('1.0.0')
        before, _ = discovery.discover('codex', self.root)
        with mock.patch.object(discovery, '_running_paths', return_value={os.path.normcase(str(exe))}):
            after, _ = discovery.discover('codex', self.root)
        self.assertIsNone(before[0]['running'])
        self.assertTrue(after[0]['running'])
        self.assertEqual(before[0]['id'], after[0]['id'])

    def test_running_old_version_wins_and_shows_version(self):
        old = self.extension('1.0.0')
        new = self.extension('2.0.0')
        with mock.patch.object(discovery, '_running_paths', return_value={os.path.normcase(str(old))}):
            found, _ = discovery.discover('codex', self.root)
        a = next(c for c in found if c['path'] == str(old))
        b = next(c for c in found if c['path'] == str(new))
        self.assertEqual((a['extension_version'], a['version_status'], a['prerelease']), ('1.0.0', 'older', False))
        self.assertTrue(a['recommended'])
        self.assertFalse(b['recommended'])

    def test_known_bin_before_large_unrelated_tree(self):
        exe = self.extension('1.0.0')
        junk = exe.parents[2] / 'node_modules'
        junk.mkdir()
        for i in range(5100):
            (junk / str(i)).touch()
        found, errors = discovery.discover('codex', self.root)
        self.assertTrue(any(c['path'] == str(exe) for c in found))
        self.assertFalse(any('scan limit' in e for e in errors))

    def test_quoted_path_and_relative_warnings(self):
        folder = self.home / 'path with spaces'
        folder.mkdir()
        exe = folder / ('claude.exe' if os.name == 'nt' else 'claude')
        exe.write_bytes(b'native')
        os.environ['PATH'] = os.pathsep.join((f'"{folder}"', 'relative-a', 'relative-b'))
        found, errors = discovery.discover('claude', self.root)
        self.assertTrue(any(c['path'] == str(exe) and 'PATH' in c['sources'] for c in found))
        self.assertEqual(errors.count('PATH: absolute path required'), 1)

    def test_fallback_finds_nonstandard_extension_binary(self):
        exe = self.extension('1.0.0')
        other = exe.parents[2] / 'unusual/deep' / exe.name
        other.parent.mkdir(parents=True)
        exe.rename(other)
        found, errors = discovery.discover('codex', self.root)
        self.assertFalse(errors)
        self.assertTrue(any(c['path'] == str(other) for c in found))

    def test_known_claude_resource_skips_unrelated_tree(self):
        extension = self.root / 'extension'
        binary = extension / 'resources/native-binary' / ('claude.exe' if os.name == 'nt' else 'claude')
        binary.parent.mkdir(parents=True)
        binary.write_bytes(b'native')
        junk = extension / 'node_modules'
        junk.mkdir()
        original_scandir = discovery.os.scandir

        def scan(path):
            if Path(path) == junk:
                self.fail('unrelated tree was traversed')
            return original_scandir(path)

        with mock.patch.object(discovery.os, 'scandir', side_effect=scan):
            self.assertEqual(list(discovery._walk_executables(extension, 'claude', [])), [binary])

    def test_npm_native_and_bad_environment_path(self):
        prefix = self.home / '.npm-global'
        name = 'codex.exe' if os.name == 'nt' else 'codex'
        exe = prefix / 'lib/node_modules/@openai/codex/vendor' / name
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b'native')
        os.environ['AGENT_DISPATCH_CODEX'] = 'bad\0path'
        found, errors = discovery.discover('codex', self.root)
        self.assertTrue(any(c['path'] == str(exe) for c in found))
        self.assertTrue(any('NUL' in e for e in errors))

    def test_invalid_manifest_and_script_are_not_recommended(self):
        exe = self.extension('1.0.0')
        exe.write_bytes(b'#!/bin/sh\n')
        manifest = exe.parents[2] / 'package.json'
        manifest.write_text(json.dumps({'publisher': 'openai', 'name': 'chatgpt', 'version': None}), encoding='utf-8')
        found, errors = discovery.discover('codex', self.root)
        candidate = next(c for c in found if c['path'] == str(exe))
        self.assertEqual(candidate['version_status'], 'unknown')
        self.assertIsNone(candidate['prerelease'])
        self.assertFalse(candidate['recommended'])
        self.assertTrue(any('invalid version' in e for e in errors))

    def test_version_downgrade_in_place_changes_id(self):
        exe = self.extension('2.0.0')
        before, _ = discovery.discover('codex', self.root)
        manifest = exe.parents[2] / 'package.json'
        manifest.write_text(json.dumps({'publisher': 'openai', 'name': 'chatgpt', 'version': '1.0.0'}), encoding='utf-8')
        after, _ = discovery.discover('codex', self.root)
        self.assertNotEqual(before[0]['id'], after[0]['id'])
        self.assertEqual(after[0]['extension_version'], '1.0.0')

    def test_nul_extension_root_does_not_hide_other_candidates(self):
        exe = self.extension('1.0.0')
        os.environ['VSCODE_EXTENSIONS'] = str(self.root) + '\0invalid'
        found, errors = discovery.discover('codex', self.root)
        self.assertTrue(any(c['path'] == str(exe) for c in found))
        self.assertTrue(errors)


if __name__ == '__main__':
    unittest.main()
