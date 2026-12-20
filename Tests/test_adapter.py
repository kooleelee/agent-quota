"""Hermes adapter: a private profile and a fixture program; never a real quota CLI."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_support  # noqa: E402
from test_runtime import fixture_program  # noqa: E402

spec = importlib.util.spec_from_file_location('quota_adapter', ROOT/'__init__.py')
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)


@unittest.skipUnless(sys.platform == 'darwin', 'macOS runtime')
class AdapterTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve()
        self.cache = self.folder/'cache'/'agent-quota'
        self.config = {'display': {'language': 'en'}}
        modules = {'hermes_cli.config': SimpleNamespace(load_config=lambda: self.config),
                   'hermes_constants': SimpleNamespace(get_hermes_home=lambda: self.folder)}
        override = patch.dict(sys.modules, modules)
        override.start()
        self.addCleanup(override.stop)

    def fake_run(self, stdout='report', returncode=0, stderr=''):
        result = SimpleNamespace(stdout=stdout, stderr=stderr, returncode=returncode)
        return patch.object(adapter.subprocess, 'run', return_value=result)

    def test_command_language_and_environment(self):
        names = ('LC_CTYPE', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME', 'CODEX_HOME', 'CLAUDE_CONFIG_DIR')
        for preference, locale, expected in [('auto', 'zh_TW', 'zh'), ('en', 'zh_CN', 'en'), ('cmn-Hans', 'en', 'zh'),
                                             ('yue', 'en', 'zh'), ('und', 'zh', 'zh'), ('fr', 'zh', 'en')]:
            self.config = {'display': {'language': preference}}
            environ = dict({name: '/test' for name in names}, LC_ALL='C', LANG=locale, OPENAI_API_KEY='fake', TZ='UTC')
            with self.subTest(preference=preference), patch.dict(os.environ, environ, clear=True), self.fake_run() as proc:
                self.assertEqual(adapter.quota(), 'report')
                args, kwargs = proc.call_args
                self.assertEqual(args[0], [sys.executable, '-I', '-X', 'utf8', '-X', f'pycache_prefix={self.cache/"pycache"}',
                                           str(ROOT/'agent-quota'), expected])
                self.assertEqual(kwargs['timeout'], build_support.QUERY_TIMEOUT + 15)
                self.assertEqual(kwargs['cwd'], ROOT)
                for name in names:
                    self.assertIn(name, kwargs['env'])
                self.assertNotIn('OPENAI_API_KEY', kwargs['env'])
                self.assertNotIn('TZ', kwargs['env'])

    def test_failures(self):
        cases = [(dict(side_effect=OSError()), 'could not run', '无法运行'),
                 (dict(side_effect=subprocess.TimeoutExpired('x', 1)), 'timed out', '超时'),
                 (dict(return_value=SimpleNamespace(stdout='', stderr='first\nTraceback: boom\n', returncode=1)), 'boom', 'boom'),
                 (dict(return_value=SimpleNamespace(stdout='partial', stderr='', returncode=1)), 'could not run', '无法运行')]
        for options, english, chinese in cases:
            for lang, text in (('en', english), ('zh', chinese)):
                self.config = {'display': {'language': lang}}
                with self.subTest(options=options, lang=lang), patch.object(adapter.subprocess, 'run', **options):
                    message = adapter.quota()
                    self.assertIn(text, message)
                    self.assertNotIn('partial', message)
                    self.assertNotIn('Swift', message)

    def test_unsafe_cache_runs_without_writing(self):
        self.cache.parent.mkdir(mode=0o700)
        for case in ('symlink', 'shared parent', 'shared cache'):
            with self.subTest(case=case):
                self.cache.parent.chmod(0o700)
                if self.cache.is_symlink():
                    self.cache.unlink()
                elif self.cache.exists():
                    self.cache.rmdir()
                if case == 'symlink':
                    self.cache.symlink_to(self.folder)
                elif case == 'shared parent':
                    self.cache.parent.chmod(0o775)
                else:
                    self.cache.mkdir()
                    self.cache.chmod(0o777)
                with self.fake_run() as proc:
                    self.assertEqual(adapter.quota(), 'report')
                self.assertEqual(proc.call_args.args[0][1:5], ['-I', '-X', 'utf8', '-B'])
        self.cache.parent.chmod(0o700)

    def test_real_program_caches_bytecode_and_removes_swift_builds(self):
        (self.folder/'bin').mkdir(mode=0o700)
        program = fixture_program(self.folder/'bin'/'agent-quota', sys.executable)
        self.cache.mkdir(parents=True, mode=0o700)
        modules = self.cache/'swift-modules'/'deep'
        modules.mkdir(parents=True)
        (modules/'Foundation.pcm').write_text('x')
        binaries = [self.cache/('a' * 64), self.cache/('b' * 64)]
        keep = [self.cache/'notes.txt', self.cache/('c' * 63)]
        for path in binaries + keep:
            path.write_text('x')
        outside = self.folder/'outside'
        outside.mkdir()
        (outside/'file').write_text('keep')
        (self.cache/('d' * 64)).symlink_to(outside/'file')
        with patch.object(adapter, 'PROGRAM', program), \
                patch.dict(os.environ, {'PATH': '/usr/bin:/bin', 'HOME': str(self.folder), 'LANG': 'en_US'}, clear=True):
            report = adapter.quota()
        self.assertIn('Not found: codex', report)
        self.assertTrue(any((self.cache/'pycache').rglob('cli.*.pyc')), 'bytecode not cached')
        self.assertFalse((self.cache/'swift-modules').exists())
        self.assertFalse(any(binary.exists() for binary in binaries))
        self.assertTrue(all(path.exists() for path in keep))
        self.assertTrue((self.cache/('d' * 64)).is_symlink())
        self.assertTrue((outside/'file').exists())

    def test_swift_builds_kept_when_the_run_fails(self):
        self.cache.mkdir(parents=True, mode=0o700)
        (self.cache/'swift-modules').mkdir()
        with self.fake_run(stdout='', returncode=1):
            adapter.quota()
        self.assertTrue((self.cache/'swift-modules').exists())

    def test_other_platforms(self):
        with patch.object(adapter.sys, 'platform', 'linux'), self.fake_run() as proc:
            self.assertIn('macOS', adapter.run_report(None, ['en'], chinese=False))
            proc.assert_not_called()

    def test_rejects_arguments_without_querying(self):
        for lang, expected in (('en', 'Usage: /acc'), ('zh', '用法：/acc')):
            self.config = {'display': {'language': lang}}
            with self.fake_run() as proc:
                for ok in ('', '   ', None):
                    self.assertEqual(adapter.quota(ok), 'report')
                self.assertEqual(proc.call_count, 3)
                proc.reset_mock()
                for bad in ('zh', 'en', 'monospace', '--layout chat', 123):
                    self.assertEqual(adapter.quota(bad), expected)
                proc.assert_not_called()

    def test_register(self):
        commands = []
        context = SimpleNamespace(plugin_id='agent-quota',
                                  register_command=lambda name, handler, description='': commands.append(name))
        adapter.register(context)
        self.assertEqual(commands, ['acc'])
        # An existing /acc quick command or the old hermes-acc plugin wins: register nothing.
        self.config = {'quick_commands': {'/ACC': {}}}
        with self.assertLogs(adapter.__name__, level='WARNING') as logs:
            adapter.register(context)
        self.assertTrue(any('skipping registration' in msg for msg in logs.output))
        self.config = {}
        (self.folder/'plugins'/'hermes-acc').mkdir(parents=True)
        with self.assertLogs(adapter.__name__, level='WARNING') as logs:
            adapter.register(context)
        self.assertTrue(any('skipping registration' in msg for msg in logs.output))
        self.assertEqual(commands, ['acc'])

    def test_query_timeout_matches_the_program(self):
        from agent_quota import constants
        self.assertEqual(adapter.query_timeout(), constants.QUERY_TIMEOUT)
        self.assertEqual(build_support.QUERY_TIMEOUT, constants.QUERY_TIMEOUT)


if __name__ == '__main__':
    unittest.main()
