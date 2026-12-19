"""Claude Code /acc hook and plugin manifests. Offline: a stub runtime, never a real quota CLI."""
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import unittest
from importlib.util import module_from_spec, spec_from_file_location

ROOT = Path(__file__).resolve().parent.parent
spec = spec_from_file_location('claude_hook_under_test', ROOT/'claude_hook.py')
hook = module_from_spec(spec)
spec.loader.exec_module(hook)
build_spec = spec_from_file_location('build_support_under_test', ROOT/'build_support.py')
build = module_from_spec(build_spec)
build_spec.loader.exec_module(build)


class StubRuntime:
    def __init__(self, language='en', report='report'):
        self.language, self.report, self.calls, self.environ = language, report, [], None

    def _language(self, preference, environ=None):
        self.environ = environ
        return self.language

    def run_report(self, cache, args, *, chinese):
        self.calls.append((cache, args, chinese))
        return self.report


def event(name='agent-quota:acc', args=''):
    return {'hook_event_name': 'UserPromptExpansion', 'expansion_type': 'slash_command',
            'command_name': name, 'command_args': args, 'prompt': f'/{name} {args}'.strip()}


class HookTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(hook.parse(''), (None, None))
        self.assertEqual(hook.parse(' ZH '), ('zh', None))
        self.assertEqual(hook.parse('monospace en'), ('en', 'monospace'))
        self.assertEqual(hook.parse('--layout chat zh'), ('zh', 'chat'))
        for bad in ('fr', 'zh en', 'chat monospace', '--layout', '--layout zh', 'zh --mcp', 'zh; rm'):
            self.assertIsNone(hook.parse(bad), bad)

    def test_blocks_with_report_and_hides_prompt(self):
        runtime = StubRuntime(report='Remaining\nCodex')
        output = json.loads(hook.answer(event(), '/data', {}, runtime))
        self.assertEqual(output['decision'], 'block')
        self.assertEqual(output['reason'], 'Remaining\nCodex')
        self.assertEqual(output['hookSpecificOutput'],
                         {'hookEventName': 'UserPromptExpansion', 'suppressOriginalPrompt': True})
        self.assertEqual(runtime.calls, [(Path('/data/cache'), ['en', '--layout', 'chat'], False)])

    def test_layout_and_language(self):
        cases = [({'CLAUDE_CODE_ENTRYPOINT': 'cli'}, '', ['en', '--layout', 'monospace']),
                 ({'CLAUDE_CODE_ENTRYPOINT': 'claude-desktop'}, '', ['en', '--layout', 'chat']),
                 ({'CLAUDE_CODE_ENTRYPOINT': 'cli'}, 'zh chat', ['zh', '--layout', 'chat']),
                 ({}, 'monospace', ['en', '--layout', 'monospace'])]
        for environ, args, expected in cases:
            runtime = StubRuntime()
            hook.answer(event(args=args), '/data', environ, runtime)
            self.assertEqual(runtime.calls[0][1], expected, (environ, args))
            self.assertEqual(runtime.calls[0][2], expected[0] == 'zh')

    def test_short_name(self):
        runtime = StubRuntime()
        self.assertIn('block', hook.answer(event('acc'), '/data', {}, runtime))
        self.assertEqual(len(runtime.calls), 1)

    def test_invalid_input_never_queries(self):
        for args in ('fr', 'zh en', '--mcp'):
            runtime = StubRuntime()
            reason = json.loads(hook.answer(event(args=args), '/data', {}, runtime))['reason']
            self.assertIn('Usage', reason)
            self.assertEqual(runtime.calls, [])

    def test_without_data_folder_runs_without_cache(self):
        for data in ('', 'relative'):
            runtime = StubRuntime()
            self.assertEqual(json.loads(hook.answer(event(), data, {}, runtime))['reason'], 'report')
            self.assertEqual(runtime.calls, [(None, ['en', '--layout', 'chat'], False)])
        runtime = StubRuntime(language='zh')
        self.assertIn('用法', json.loads(hook.answer(event(args='x'), '/data', {}, runtime))['reason'])

    def test_unrelated_events_pass_through(self):
        runtime = StubRuntime()
        for other in (None, [], {'hook_event_name': 'UserPromptSubmit', 'prompt': '/acc'},
                      event('other-plugin:acc'), event('accept')):
            self.assertEqual(hook.answer(other, '/data', {}, runtime), '')
        self.assertEqual(runtime.calls, [])

    def test_empty_report(self):
        reason = json.loads(hook.answer(event(), '/data', {}, StubRuntime(report='')))['reason']
        self.assertIn('no output', reason)

    def run_script(self, stdin, *args, env=None):
        # The command line from hooks/hooks.json, so its interpreter flags are tested too.
        (entry,) = json.loads((ROOT/'hooks'/'hooks.json').read_text(encoding='utf-8'))['hooks']['UserPromptExpansion']
        command = entry['hooks'][0]['command'].replace('${CLAUDE_PLUGIN_ROOT}', str(ROOT)).replace('"${CLAUDE_PLUGIN_DATA}"', '')
        return subprocess.run([*shlex.split(command), *args], input=stdin, capture_output=True, text=True, timeout=30,
                              cwd='/', env=env)

    def test_script_loads_real_adapter(self):
        result = self.run_script(json.dumps(event(args='fr')), '/data')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Usage', json.loads(result.stdout)['reason'])

    def test_script_starts_under_locales_without_a_codeset(self):
        # Python 3.9 stops before running any code under LANG=zh_CN unless it runs with -X utf8.
        for lang in ('zh_CN', 'en_US', 'de_DE', 'C', 'zh_CN.UTF-8'):
            with self.subTest(lang=lang):
                result = self.run_script(json.dumps(event(args='x')), '/data', env={'PATH': '/usr/bin:/bin', 'LANG': lang})
                self.assertEqual(result.returncode, 0, result.stderr)
                reason = json.loads(result.stdout)['reason']
                self.assertIn('用法' if lang.startswith('zh') else 'Usage', reason)

    def test_language_uses_given_environment(self):
        runtime = StubRuntime()
        environ = {'LANG': 'zh_CN.UTF-8'}
        hook.answer(event(), '/data', environ, runtime)
        self.assertIs(runtime.environ, environ)
        self.assertEqual(hook.load_runtime()._language(None, environ), 'zh')

    def test_empty_argument_falls_back_to_variable(self):
        from unittest.mock import patch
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
        runtime = StubRuntime()
        self.assertEqual(hook.answer(start, '/data', {}, runtime), '')
        self.assertEqual(runtime.calls, [])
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
        # The adapter allows QUERY_TIMEOUT + 15 s for the program; the hook must outlast it.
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


if __name__ == '__main__':
    unittest.main()
