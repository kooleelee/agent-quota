"""Use a private profile and a stub compiler; never invoke a real quota CLI."""
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('quota_adapter', ROOT/'__init__.py')
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)
REAL_PREBUILD = adapter.prebuild


@unittest.skipUnless(os.name == 'posix', 'uses POSIX file permissions and flock')
class AdapterTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.cache = self.folder/'cache'/'agent-quota'
        self.cache.mkdir(parents=True,mode=0o700)
        modules = {'hermes_cli.config': SimpleNamespace(load_config=lambda: {'display':{'language':'en'}}),
                   'hermes_constants': SimpleNamespace(get_hermes_home=lambda: self.folder)}
        # Never start a real detached build: the tests below call prebuild itself where needed.
        for override in (patch.dict(sys.modules, modules), patch.object(sys,'platform','darwin'),
                         patch.object(adapter, 'prebuild', return_value=None)):
            override.start()
            self.addCleanup(override.stop)

    def test_busy_cache(self):
        lock = adapter._locked
        with lock(self.cache, exclusive=True, wait=0), \
             patch.object(adapter, '_locked', side_effect=lambda cache, exclusive, wait: lock(cache, exclusive, wait=0)), \
             patch.object(adapter.subprocess, 'run') as proc:
            for lang, message in [('zh', '正忙'), ('en', 'busy')]:
                with patch.object(sys.modules['hermes_cli.config'], 'load_config',
                                  return_value={'display': {'language': lang}}):
                    result = adapter.quota()
                    self.assertIn(message, result)
                    self.assertNotIn('Swift', result)
            proc.assert_not_called()

    def test_adapter(self):
        for preference, locale, expected in [('auto','zh_TW','zh'), ('en','zh_CN','en'),
                                             ('cmn-Hans','en','zh'), ('yue','en','zh'),
                                             ('und','zh','zh'), ('fr','zh','en')]:
            config = {'display':{'language':preference}}
            modules = {'hermes_cli.config':SimpleNamespace(load_config=lambda: config),
                       'hermes_constants':SimpleNamespace(get_hermes_home=lambda: self.folder)}
            with patch.dict(sys.modules,modules), patch.dict(os.environ,{'LC_ALL':'C','LANG':locale,'LC_CTYPE':'C','XDG_CONFIG_HOME':'/test','XDG_DATA_HOME':'/test','XDG_CACHE_HOME':'/test','CODEX_HOME':'/test','CLAUDE_CONFIG_DIR':'/test','OPENAI_API_KEY':'fake'},clear=True), \
                 patch.object(adapter.subprocess,'run',side_effect=OSError()) as proc:
                error = adapter.quota()
                self.assertEqual('无法' in error, expected=='zh',preference)
                self.assertEqual(proc.call_args.kwargs['timeout'],240)
                def compile_or_run(args, **kwargs):
                    if args[0] == '/usr/bin/xcrun':
                        args[-1].touch(mode=0o700)
                    return SimpleNamespace(stdout='fixture')
                proc.side_effect = compile_or_run
                self.assertEqual(adapter.quota(), 'fixture')
                binary, language = proc.call_args.args[0]
                child = proc.call_args.kwargs['env']
                for key in ('LC_CTYPE','XDG_CONFIG_HOME','XDG_DATA_HOME','XDG_CACHE_HOME','CODEX_HOME','CLAUDE_CONFIG_DIR'):
                    self.assertIn(key, child)
                self.assertNotIn('OPENAI_API_KEY',child)
                binary.unlink()
                self.assertEqual(language, expected)

    @staticmethod
    def compiler(args, **kwargs):
        if args[0] == '/usr/bin/xcrun':
            source = next(p for p in args if str(p).endswith('AgentQuotaVersion.swift'))
            assert 'static let value' in source.read_text()
            args[-1].touch(mode=0o700)
        return SimpleNamespace(stdout='ok')

    def test_private_module_cache(self):
        modules = self.cache/'swift-modules'
        with patch.object(adapter.subprocess, 'run', side_effect=self.compiler) as proc:
            self.assertEqual(adapter.quota(), 'ok')
            compile_call, run_call = proc.call_args_list
            args = compile_call.args[0]
            self.assertIn('-module-cache-path', args)
            self.assertEqual(Path(args[args.index('-module-cache-path') + 1]), modules)
            self.assertEqual(compile_call.kwargs['env']['CLANG_MODULE_CACHE_PATH'], str(modules))
            self.assertEqual(modules.stat().st_mode & 0o777, 0o700)
            self.assertEqual(run_call.kwargs['timeout'], 28)

    def test_module_cache_link_refused(self):
        (self.cache/'swift-modules').symlink_to(self.folder)
        with patch.object(adapter.subprocess, 'run', side_effect=self.compiler) as proc:
            self.assertIn('could not', adapter.quota())
            proc.assert_not_called()

    def copy_sources(self, root):
        (self.folder/'Sources').mkdir()
        (self.folder/'plugin.yaml').write_bytes((root/'plugin.yaml').read_bytes())
        for name in ('Format.swift', 'MCP.swift', 'AgentQuota.swift'):
            (self.folder/'Sources'/name).write_bytes((root/'Sources'/name).read_bytes())

    def test_custom_query_budget(self):
        # A provider with a longer timeout must also extend the outer process budget.
        root = ROOT
        self.copy_sources(root)
        source = (root/'build_support.py').read_text().replace('AGY_SECONDS = 22', 'AGY_SECONDS = 35')
        (self.folder/'build_support.py').write_text(source)
        with patch.object(adapter, '__file__', str(self.folder/'__init__.py')), \
             patch.object(adapter.subprocess, 'run', side_effect=self.compiler) as proc:
            self.assertEqual(adapter.quota(), 'ok')
            self.assertEqual(proc.call_args.kwargs['timeout'], 39)

    def test_cache(self):
        for i in range(3):
            old = self.cache/(str(i)*64)
            old.touch(mode=0o700)
            os.utime(old,(10+i,10+i))
        link = self.cache/('c'*64)
        link.symlink_to(old)
        other = self.cache/'other'
        other.touch()
        with patch.object(adapter.subprocess,'run',side_effect=self.compiler) as proc:
            self.assertEqual(adapter.quota(),'ok')
            self.assertEqual(adapter.quota(),'ok')
            self.assertEqual(proc.call_count,3)
        self.assertTrue(link.is_symlink() and other.exists() and old.exists())
        for i in (0,1):
            self.assertFalse((self.cache/(str(i)*64)).exists())

    def test_build_only(self):
        # The detached prebuild compiles with the longer budget and runs nothing.
        with patch.object(adapter.subprocess, 'run', side_effect=self.compiler) as proc:
            self.assertFalse(adapter.is_built(self.cache))
            self.assertEqual(adapter.run_cached(self.cache, None, chinese=False, build_timeout=600), '')
            self.assertEqual([call.args[0][0] for call in proc.call_args_list], ['/usr/bin/xcrun'])
            self.assertEqual(proc.call_args.kwargs['timeout'], 600)
            self.assertIn('-wmo', proc.call_args.args[0])
            self.assertTrue(adapter.is_built(self.cache))
            self.assertEqual(adapter.run_cached(self.cache, None, chinese=False), '')
            self.assertEqual(proc.call_count, 1)

    def test_prebuild_starts_one_detached_build(self):
        with patch.object(adapter.subprocess, 'Popen') as popen, patch.object(adapter.threading, 'Thread') as thread:
            self.assertIs(REAL_PREBUILD(self.cache), popen.return_value)
            command, options = popen.call_args.args[0], popen.call_args.kwargs
            self.assertEqual(command[:3], [sys.executable, '-I', '-B'])
            self.assertEqual(command[-2:], ['--prebuild', str(self.cache)])
            self.assertTrue(options['start_new_session'])
            for stream in ('stdin', 'stdout', 'stderr'):
                self.assertIs(options[stream], adapter.subprocess.DEVNULL)
            thread.return_value.start.assert_called_once()
        with patch.object(adapter.subprocess, 'run', side_effect=self.compiler):
            adapter.run_cached(self.cache, None, chinese=False)
        with patch.object(adapter.subprocess, 'Popen') as popen:
            self.assertIsNone(REAL_PREBUILD(self.cache))
            popen.assert_not_called()

    def test_prebuild_entry_point(self):
        import runpy
        with patch.object(sys, 'argv', ['__init__.py', '--prebuild', str(self.cache)]), \
             patch.object(adapter.subprocess, 'run', side_effect=self.compiler) as proc:
            runpy.run_path(str(ROOT/'__init__.py'), run_name='__main__')
        self.assertEqual([call.args[0][0] for call in proc.call_args_list], ['/usr/bin/xcrun'])
        self.assertEqual(proc.call_args.kwargs['timeout'], 600)
        self.assertTrue(adapter.is_built(self.cache))

    def test_slow_build_answers_while_it_continues(self):
        running = SimpleNamespace(poll=lambda: None)
        with patch.object(adapter, 'prebuild', return_value=running) as prebuild, \
             patch.object(adapter, '_BUILD_WAIT', 0.3), patch.object(adapter.subprocess, 'run') as proc:
            for lang, message in [('zh', '正在编译'), ('en', 'compiling')]:
                with patch.object(sys.modules['hermes_cli.config'], 'load_config',
                                  return_value={'display': {'language': lang}}):
                    self.assertIn(message, adapter.quota())
            prebuild.assert_called_with(self.cache)
            proc.assert_not_called()

    def test_finished_or_failed_build_goes_on_to_query(self):
        # A build that ended, built or not, hands over to run_cached, which reports any error.
        for process in (SimpleNamespace(poll=lambda: 0), SimpleNamespace(poll=lambda: 1), None):
            with patch.object(adapter, 'prebuild', return_value=process), \
                 patch.object(adapter.subprocess, 'run', side_effect=self.compiler):
                self.assertEqual(adapter.quota(), 'ok')

    def test_register_prebuilds_except_in_the_install_check(self):
        commands = []
        def context(plugin_id):
            return SimpleNamespace(plugin_id=plugin_id,
                                   register_command=lambda name, handler, description='': commands.append(name))
        with patch.object(adapter, 'prebuild') as prebuild:
            adapter.register(context('hermes_validate_probe_plugin'))
            prebuild.assert_not_called()
            adapter.register(context('agent-quota'))
            prebuild.assert_called_once_with(self.cache)
        self.assertEqual(commands, ['acc', 'acc'])
        # Hermes' install check names its stand-in context this way.
        hermes = Path('/Applications/Hermes Agent.app/Contents/Resources/agent-payload/hermes-agent/hermes_cli/plugin_validate.py')
        if hermes.exists():
            self.assertIn(f'plugin_id = "{adapter._VALIDATE_PROBE}"', hermes.read_text())

    def test_build_helper_is_private_and_uses_current_source(self):
        import py_compile
        root = ROOT
        self.copy_sources(root)
        helper = self.folder/'build_support.py'
        source = (root/helper.name).read_text() + '''
import sys
assert sys.argv[0] == 'host'
assert __name__ not in sys.modules
'''
        # A timestamp-based pyc can look valid after a same-size edit in one second.
        helper.write_text(source.replace("'host'", "'old!'"))
        stamp = helper.stat().st_mtime_ns
        py_compile.compile(str(helper), doraise=True, invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP)
        helper.write_text(source)
        os.utime(helper, ns=(stamp, stamp))
        with patch.object(adapter, '__file__', str(self.folder/'__init__.py')), \
             patch.object(sys, 'argv', ['host']), patch.object(adapter.subprocess, 'run', side_effect=self.compiler):
            self.assertEqual(adapter.quota(), 'ok')

    def test_concurrent_first_use(self):
        from concurrent.futures import ThreadPoolExecutor
        import time
        builds = []
        def delayed(args, **kwargs):
            if args[0] == '/usr/bin/xcrun':
                builds.append(args[0])
                time.sleep(0.1)
            return self.compiler(args, **kwargs)
        with patch.object(adapter.subprocess,'run',side_effect=delayed), ThreadPoolExecutor(3) as pool:
            self.assertEqual(list(pool.map(adapter.quota, ['']*3)), ['ok']*3)
        self.assertEqual(len(builds),1)

    def test_failed_run_not_preferred_over_previous_success(self):
        previous = self.cache/('1'*64)
        previous.touch(mode=0o700)
        def fail(args, **kwargs):
            if args[0] != '/usr/bin/xcrun':
                raise OSError()
            return self.compiler(args, **kwargs)
        with patch.object(adapter.subprocess,'run',side_effect=fail):
            self.assertIn('could not', adapter.quota())
        current = self.cache/('2'*64)
        current.touch(mode=0o700)
        adapter._prune(current)
        self.assertTrue(previous.exists())

    def test_symlink_cache_rejected(self):
        self.cache.rmdir()
        self.cache.symlink_to(self.folder)
        with patch.object(adapter.subprocess,'run',side_effect=OSError()) as proc:
            self.assertIn('cannot use its cache folder',adapter.quota())
            proc.assert_not_called()

    def test_shared_cache_parent_named_not_swift(self):
        # A group-writable parent (umask 002) is reported as a folder problem, not a toolchain one.
        self.cache.parent.chmod(0o775)
        self.addCleanup(self.cache.parent.chmod, 0o700)
        with patch.object(adapter.subprocess,'run',side_effect=OSError()) as proc:
            message = adapter.quota()
            proc.assert_not_called()
        self.assertIn(str(self.cache.parent), message)
        self.assertNotIn('Swift', message)

    def test_no_cleanup_on_failure(self):
        for i in range(3):
            (self.cache/(str(i)*64)).touch(mode=0o700)
        def fail(args, **kwargs):
            if args[0] != '/usr/bin/xcrun':
                raise OSError()
            return self.compiler(args, **kwargs)
        with patch.object(adapter.subprocess,'run',side_effect=fail):
            self.assertIn('could not', adapter.quota())
        self.assertTrue(all((self.cache/(str(i)*64)).exists() for i in range(3)))


if __name__ == '__main__':
    unittest.main()
