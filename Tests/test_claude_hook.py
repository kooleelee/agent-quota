"""Claude Code /acc single-process hook and plugin manifests. Offline: stub fetch, never a real quota CLI."""
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from importlib.util import module_from_spec, spec_from_file_location
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agent_quota import models  # noqa: E402
spec = spec_from_file_location('claude_hook_under_test', ROOT/'claude_hook.py')
hook = module_from_spec(spec)
spec.loader.exec_module(hook)
build_spec = spec_from_file_location('build_support_under_test', ROOT/'build_support.py')
build = module_from_spec(build_spec)
build_spec.loader.exec_module(build)


def sample_rows():
    win = models.QuotaWindow(('hours', 5), 0.97, models.UNTOUCHED)
    return {
        models.CODEX.id: ('snapshot', models.ProviderSnapshot([models.QuotaGroup('Codex', [win])])),
        models.CLAUDE_CODE.id: ('failure', models.CLI_NOT_FOUND),
        models.ANTIGRAVITY.id: ('failure', models.CLI_NOT_FOUND),
    }


def event(name='agent-quota:acc', args=''):
    return {'hook_event_name': 'UserPromptExpansion', 'expansion_type': 'slash_command',
            'command_name': name, 'command_args': args, 'prompt': f'/{name} {args}'.strip()}


class HookTests(unittest.TestCase):
    def setUp(self):
        self._saved_pycache = (sys.pycache_prefix, sys.dont_write_bytecode)
        self.addCleanup(self._restore_pycache)

    def _restore_pycache(self):
        sys.pycache_prefix, sys.dont_write_bytecode = self._saved_pycache

    def test_parse(self):
        for ok in (None, '', '   ', '\t\n '):
            self.assertTrue(hook.parse(ok), repr(ok))
        for bad in ('zh', 'en', 'chat', 'monospace', '--layout chat', 'fr', 'zh en', 'zh --mcp', 'zh; rm', False, 0, []):
            self.assertFalse(hook.parse(bad), repr(bad))

    def test_blocks_with_report_and_hides_prompt(self):
        calls = []
        output = json.loads(hook.answer(event(), '', {'LANG': 'en_US.UTF-8'}, fetch=lambda: calls.append(1) or sample_rows()))
        self.assertEqual(output['decision'], 'block')
        self.assertIn('Remaining\u00a0\u00a0\u2800', output['reason'])
        self.assertIn('Codex', output['reason'])
        self.assertIn('𝟿𝟽%', output['reason'])
        self.assertEqual(output['hookSpecificOutput'],
                         {'hookEventName': 'UserPromptExpansion', 'suppressOriginalPrompt': True})
        self.assertEqual(calls, [1])

    def test_layout_and_language(self):
        cases = [({'CLAUDE_CODE_ENTRYPOINT': 'cli', 'LANG': 'en_US.UTF-8'}, 'Remaining          Resets in'),
                 ({'CLAUDE_CODE_ENTRYPOINT': 'claude-desktop', 'LANG': 'en_US.UTF-8'}, 'Remaining\u00a0\u00a0\u2800'),
                 ({'CLAUDE_CODE_ENTRYPOINT': 'cli', 'LANG': 'zh_CN.UTF-8'}, '剩余额度           距重置'),
                 ({'LANG': 'zh_CN.UTF-8'}, '剩余额度\u00a0\u00a0\u00a0\u00a0\u2800')]
        for environ, expected in cases:
            output = json.loads(hook.answer(event(args='   '), '', environ, fetch=sample_rows))
            self.assertTrue(output['reason'].startswith(expected), (environ, output['reason']))

    def test_short_name(self):
        calls = []
        self.assertIn('block', hook.answer(event('acc'), '', {'LANG': 'en_US.UTF-8'}, fetch=lambda: calls.append(1) or sample_rows()))
        self.assertEqual(len(calls), 1)

    def test_arguments_rejected_without_query(self):
        for args in ('zh', 'en', 'chat', 'monospace', '--layout chat', 'fr', '--mcp'):
            calls = []
            reason = json.loads(hook.answer(event(args=args), '', {'LANG': 'en_US.UTF-8'}, fetch=lambda: calls.append(1) or sample_rows()))['reason']
            self.assertEqual(reason, 'Usage: /acc')
            self.assertEqual(calls, [])

    def test_without_data_folder_runs_without_cache(self):
        for data in ('', 'relative'):
            sys.pycache_prefix, sys.dont_write_bytecode = None, True
            reason = json.loads(hook.answer(event(), data, {'LANG': 'en_US.UTF-8'}, fetch=sample_rows))['reason']
            self.assertIn('Codex', reason)
            self.assertIsNone(sys.pycache_prefix)
            self.assertTrue(sys.dont_write_bytecode)
        self.assertEqual(json.loads(hook.answer(event(args='x'), '', {'LANG': 'zh_CN.UTF-8'}, fetch=sample_rows))['reason'], '用法：/acc')

    def test_private_cache_enables_pycache_and_cleans_swift_leftovers(self):
        with tempfile.TemporaryDirectory() as td:
            data = Path(td).resolve()
            data.chmod(0o700)
            cache = data / 'cache'
            cache.mkdir(mode=0o700)
            (cache / 'swift-modules' / 'deep').mkdir(parents=True)
            (cache / 'swift-modules' / 'deep' / 'x.pcm').write_text('x')
            old_bin = cache / ('a' * 64)
            keep = cache / 'notes.txt'
            old_bin.write_text('x'); keep.write_text('keep')
            outside = data / 'outside'
            outside.mkdir(); (outside / 'file').write_text('keep')
            link = cache / ('b' * 64)
            link.symlink_to(outside / 'file')

            sys.pycache_prefix, sys.dont_write_bytecode = None, True
            reason = json.loads(hook.answer(event(), str(data), {'LANG': 'en_US.UTF-8'}, fetch=sample_rows))['reason']
            self.assertIn('Codex', reason)
            self.assertEqual(sys.pycache_prefix, str(cache / 'pycache'))
            self.assertFalse(sys.dont_write_bytecode)
            self.assertFalse((cache / 'swift-modules').exists())
            self.assertFalse(old_bin.exists())
            self.assertTrue(keep.exists())
            self.assertTrue(link.is_symlink() and (outside / 'file').exists())

    def test_unsafe_cache_never_enables_bytecode_or_deletes_anything(self):
        with tempfile.TemporaryDirectory() as td:
            data = Path(td).resolve()
            data.chmod(0o700)
            cache = data / 'cache'
            cache.mkdir(mode=0o700)
            cache.chmod(0o777)
            marker = cache / ('a' * 64)
            marker.write_text('x')
            sys.pycache_prefix, sys.dont_write_bytecode = None, True
            hook.answer(event(), str(data), {'LANG': 'en_US.UTF-8'}, fetch=sample_rows)
            self.assertIsNone(sys.pycache_prefix)
            self.assertTrue(sys.dont_write_bytecode)
            self.assertTrue(marker.exists())

    def test_other_platforms_and_fetch_error(self):
        with patch.object(hook.sys, 'platform', 'linux'):
            en = json.loads(hook.answer(event(), '', {'LANG': 'en_US.UTF-8'}, fetch=sample_rows))['reason']
            zh = json.loads(hook.answer(event(), '', {'LANG': 'zh_CN.UTF-8'}, fetch=sample_rows))['reason']
            self.assertIn('macOS', en)
            self.assertIn('macOS', zh)
        fail = json.loads(hook.answer(event(), '', {'LANG': 'en_US.UTF-8'}, fetch=lambda: (_ for _ in ()).throw(RuntimeError('boom'))))['reason']
        self.assertIn('could not run', fail)

    def test_unrelated_events_pass_through(self):
        calls = []
        for other in (None, [], {'hook_event_name': 'UserPromptSubmit', 'prompt': '/acc'},
                      event('other-plugin:acc'), event('accept')):
            self.assertEqual(hook.answer(other, '', {}, fetch=lambda: calls.append(1) or sample_rows()), '')
        self.assertEqual(calls, [])

    def run_script(self, stdin, *args, env=None):
        # The command line from hooks/hooks.json, so its interpreter flags are tested too.
        (entry,) = json.loads((ROOT/'hooks'/'hooks.json').read_text(encoding='utf-8'))['hooks']['UserPromptExpansion']
        command = entry['hooks'][0]['command'].replace('${CLAUDE_PLUGIN_ROOT}', str(ROOT)).replace('"${CLAUDE_PLUGIN_DATA}"', '')
        return subprocess.run([*shlex.split(command), *args], input=stdin, capture_output=True, text=True, timeout=30,
                              cwd='/', env=env)

    def test_script_starts_under_locales_without_a_codeset(self):
        # Python 3.9 stops before running any code under LANG=zh_CN unless it runs with -X utf8.
        for lang in ('zh_CN', 'en_US', 'de_DE', 'C', 'zh_CN.UTF-8'):
            with self.subTest(lang=lang):
                result = self.run_script(json.dumps(event(args='x')), '/data', env={'PATH': '/usr/bin:/bin', 'LANG': lang})
                self.assertEqual(result.returncode, 0, result.stderr)
                reason = json.loads(result.stdout)['reason']
                self.assertEqual(reason, '用法：/acc' if lang.startswith('zh') else 'Usage: /acc')

    def test_empty_argument_falls_back_to_variable(self):
        import io
        seen = []
        with patch.object(hook, 'answer', lambda event, data, environ: seen.append(data) or ''), \
                patch.object(sys, 'argv', ['claude_hook.py', '']), \
                patch.object(sys, 'stdin', io.StringIO('{}')), \
                patch.dict(os.environ, {'CLAUDE_PLUGIN_DATA': '/plugin-data'}):
            hook.main()
        self.assertEqual(seen, ['/plugin-data'])

    def test_session_start_prints_nothing(self):
        # Hook configs from before 3.0 also sent SessionStart; its output would reach Claude's context.
        start = {'hook_event_name': 'SessionStart', 'source': 'startup'}
        calls = []
        self.assertEqual(hook.answer(start, '', {}, fetch=lambda: calls.append(1) or sample_rows()), '')
        self.assertEqual(calls, [])
        result = self.run_script(json.dumps(start), '/data')
        self.assertEqual((result.returncode, result.stdout), (0, ''), result.stderr)

    def test_script_ignores_bad_input(self):
        for stdin in ('', 'not json', json.dumps(event('other'))):
            result = self.run_script(stdin, '/data')
            self.assertEqual((result.returncode, result.stdout), (0, ''), stdin)


class ManifestTests(unittest.TestCase):
    def load(self, *parts):
        return json.loads(ROOT.joinpath(*parts).read_text(encoding='utf-8'))

    def test_versions_and_names_match(self):
        plugin = self.load('.claude-plugin', 'plugin.json')
        market = self.load('.claude-plugin', 'marketplace.json')
        self.assertEqual(plugin['version'], build.VERSION)
        self.assertEqual(plugin['name'], 'agent-quota')
        self.assertEqual([(p['name'], p['source']) for p in market['plugins']], [('agent-quota', './')])
        self.assertEqual(build.update_plugin_manifest(json.dumps({'name': 'x', 'version': '0.0.1'})),
                         json.dumps({'name': 'x', 'version': build.VERSION}))

    def test_hook_cannot_fall_through_to_the_model(self):
        entries = self.load('hooks', 'hooks.json')['hooks']
        self.assertEqual(set(entries), {'UserPromptExpansion'})
        (entry,) = entries['UserPromptExpansion']
        self.assertEqual(set(entry['matcher'].split('|')), set(hook.COMMANDS))
        (command,) = entry['hooks']
        self.assertEqual(command['onFailure'], 'block')
        # The hook allows QUERY_TIMEOUT + 15 s for queries; hooks.json timeout must outlast it.
        self.assertGreaterEqual(command['timeout'], build.QUERY_TIMEOUT + 20)
        self.assertIn('/usr/bin/python3 -I -B -X utf8 ', command['command'])
        self.assertIn('${CLAUDE_PLUGIN_ROOT}/claude_hook.py', command['command'])
        # Shown while the hook runs: one line, at most 80 characters.
        self.assertLessEqual(len(command['statusMessage']), 80)
        self.assertNotIn('\n', command['statusMessage'])

    def test_skill_is_user_only(self):
        text = (ROOT/'skills'/'acc'/'SKILL.md').read_text(encoding='utf-8')
        front = re.match(r'---\n(.*?)\n---\n', text, re.S)[1]
        self.assertIn('name: acc', front)
        self.assertIn('disable-model-invocation: true', front)
        self.assertNotIn('argument-hint', front)


if __name__ == '__main__':
    unittest.main()
