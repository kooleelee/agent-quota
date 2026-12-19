"""Claude Code /acc hook and plugin manifests. Offline: a stub runtime, never a real quota CLI."""
import json
import os
from pathlib import Path
import re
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
        self.language, self.report, self.calls, self.environ, self.prebuilt = language, report, [], None, []

    def prebuild(self, cache):
        self.prebuilt.append(cache)

    def _language(self, preference, environ=None):
        self.environ = environ
        return self.language

    def run_cached(self, cache, args, *, chinese):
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
        for args, data, text in [('fr', '/data', 'Usage'), ('', '', 'data directory'), ('', 'relative', 'data directory')]:
            runtime = StubRuntime()
            reason = json.loads(hook.answer(event(args=args), data, {}, runtime))['reason']
            self.assertIn(text, reason)
            self.assertEqual(runtime.calls, [])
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

    def run_script(self, stdin, *args):
        return subprocess.run(['/usr/bin/python3', '-I', '-B', str(ROOT/'claude_hook.py'), *args],
                              input=stdin, capture_output=True, text=True, timeout=30, cwd='/')

    def test_script_loads_real_adapter_without_building(self):
        # A relative data path is refused before any build or query.
        result = self.run_script(json.dumps(event()), 'relative')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('data directory', json.loads(result.stdout)['reason'])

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

    def test_session_start_prebuilds_silently(self):
        runtime = StubRuntime()
        start = {'hook_event_name': 'SessionStart', 'source': 'startup'}
        for item, data in ((start, '/data'), (start, 'relative'), (start, ''), (event(), '/data')):
            hook.prebuild(item, data, runtime)
        self.assertEqual(runtime.prebuilt, [Path('/data/cache')])
        self.assertEqual(hook.answer(start, '/data', {}, runtime), '')
        self.assertEqual(runtime.calls, [])
        # SessionStart output would reach Claude's context: print nothing, even on failure.
        result = self.run_script(json.dumps(start), 'relative')
        self.assertEqual((result.returncode, result.stdout), (0, ''), result.stderr)
        from unittest.mock import patch
        import contextlib
        import io
        printed = io.StringIO()
        with patch.object(hook, 'prebuild', side_effect=RuntimeError()), \
                patch.object(sys, 'argv', ['claude_hook.py', '/data']), \
                patch.object(sys, 'stdin', io.StringIO(json.dumps(start))), contextlib.redirect_stdout(printed):
            hook.main()
        self.assertEqual(printed.getvalue(), '')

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
        self.assertEqual(set(entries), {'UserPromptExpansion', 'SessionStart'})
        (entry,) = entries['UserPromptExpansion']
        self.assertEqual(set(entry['matcher'].split('|')), set(hook.COMMANDS))
        (command,) = entry['hooks']
        self.assertEqual(command['onFailure'], 'block')
        self.assertGreaterEqual(command['timeout'], build.BUILD_TIMEOUT + build.QUERY_TIMEOUT + 5)
        self.assertIn('/usr/bin/python3 -I -B', command['command'])
        self.assertIn('${CLAUDE_PLUGIN_ROOT}/claude_hook.py', command['command'])
        # Shown while the hook runs: one line, at most 80 characters.
        self.assertLessEqual(len(command['statusMessage']), 80)
        self.assertNotIn('\n', command['statusMessage'])
        # A new session only starts a detached build and must never delay or block the session.
        (start,) = entries['SessionStart']
        self.assertEqual(set(start['matcher'].split('|')), {'startup', 'resume'})
        (prebuild,) = start['hooks']
        self.assertEqual(prebuild['command'], command['command'])
        self.assertLessEqual(prebuild['timeout'], 30)
        self.assertNotIn('onFailure', prebuild)

    def test_skill_is_user_only(self):
        text = (ROOT/'skills'/'acc'/'SKILL.md').read_text(encoding='utf-8')
        front = re.match(r'---\n(.*?)\n---\n', text, re.S)[1]
        self.assertIn('name: acc', front)
        self.assertIn('disable-model-invocation: true', front)


if __name__ == '__main__':
    unittest.main()
