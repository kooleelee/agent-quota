"""Property-based regression suite turning every historical bug & counterexample into deterministic randomized tests."""
import ast
from contextlib import suppress
import importlib.util
import json
import os
from pathlib import Path
import random
import re
import shlex
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from agent_quota import mcp as aq_mcp, process as aq_process  # noqa: E402
import build_support
import claude_hook
import install_agent_quota
from test_runtime import fixture_program

SEED = int(os.environ.get('AGENT_QUOTA_PROP_SEED', '0x5EED2026'), 0)


def load_adapter():
    spec = importlib.util.spec_from_file_location('_aq_prop_adapter', ROOT / '__init__.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ADAPTER = load_adapter()


class PropLanguageAndHookTests(unittest.TestCase):
    """Modules 1.6, 8.3, 8.5 + C12/8.1A: Language detection, env isolation & Claude Hook zero-leak invariants."""

    def test_prop_language_precedence_and_edge_cases(self):
        rng = random.Random(SEED + 1)
        zh_codes = ['zh', 'ZH', 'zho', 'cmn', 'yue', 'zh-Hans-CN', 'zh_TW.UTF-8', 'cmn_Hans@euro']
        en_codes = ['en', 'EN', 'fr', 'de_DE.UTF-8', 'ja-JP', 'ko', 'es_ES@euro', 'eng']
        ignorable = [None, '', '   ', 'C', 'POSIX', 'C.UTF-8', 'UTF-8', 'utf-8', 'und', 'und-Hans', '123', 'auto', 'toolong']
        ws_chars = [' ', '\t', '\n', '\r', '\u00a0', '\u2009', '\u3000']
        for _ in range(250):
            pad_l = ''.join(rng.choice(ws_chars) for _ in range(rng.randint(0, 2)))
            pad_r = ''.join(rng.choice(ws_chars) for _ in range(rng.randint(0, 2)))
            keys = ['LC_ALL', 'LC_MESSAGES', 'LANGUAGE', 'LANG']
            env = {}
            expected = None
            pref_kind = rng.choice(['zh', 'en', 'ign'])
            pref = None if pref_kind == 'ign' else pad_l + rng.choice(zh_codes if pref_kind == 'zh' else en_codes) + pad_r
            if pref_kind == 'ign':
                pref = rng.choice(ignorable)
            else:
                expected = pref_kind
            for k in keys:
                kind = rng.choice(['zh', 'en', 'ign', 'absent'])
                if kind == 'absent':
                    continue
                if kind == 'ign':
                    val = rng.choice([x for x in ignorable if x is not None])
                else:
                    val = pad_l + rng.choice(zh_codes if kind == 'zh' else en_codes) + pad_r
                    if expected is None:
                        expected = kind
                env[k] = val
            if expected is not None:
                self.assertEqual(ADAPTER._language(pref, env), expected, f'pref={pref!r} env={env!r}')
            # Control chars \x1c-\x1f must not be stripped away into a valid code (C12 cross-language parity)
            for ctrl in ('\x1c', '\x1d', '\x1e', '\x1f'):
                self.assertEqual(ADAPTER._language(f'{ctrl}zh', {'LANG': 'en_US.UTF-8'}), 'en')
            # CE-17a: non-ASCII case-folding characters (Kelvin sign U+212A, long s U+017F) must not fold into ASCII codes
            for non_ascii in ('\u212ao', '\u212aO', 'e\u017f', '\u017fh'):
                self.assertEqual(ADAPTER._language(non_ascii, {'LANG': 'zh_CN.UTF-8'}), 'zh', repr(non_ascii))
            # Explicit environ must ignore os.environ
            with mock.patch.dict(os.environ, {'LC_ALL': 'zh_CN.UTF-8'}):
                self.assertEqual(ADAPTER._language(None, {'LANG': 'en_US.UTF-8'}), 'en')

    def test_prop_hook_parse_and_zero_model_leak(self):
        rng = random.Random(SEED + 2)
        # Non-string falsy/truthy JSON types and any non-empty arguments must be rejected (no-arg /acc only)
        for bad in (False, True, 0, 1, -1, 3.14, [], {}, ['zh'], {'language': 'zh'}, 'zh', 'en', 'chat', 'monospace', '--layout chat'):
            self.assertFalse(claude_hook.parse(bad), f'parse accepted invalid arg {bad!r}')
        for ok in (None, '', ' ', '  \t\n '):
            self.assertTrue(claude_hook.parse(ok), f'parse rejected empty arg {ok!r}')

        # 250 random empty & non-empty hook invocations: /acc MUST always block and suppress prompt
        fake_fetch = lambda: {}
        saved_pyc = (sys.pycache_prefix, sys.dont_write_bytecode)
        try:
            for _ in range(250):
                raw_valid = rng.choice([None, '', ' ', '  \t '])
                cmd = rng.choice(['acc', 'agent-quota:acc'])
                # Valid no-arg invocation -> blocks with report
                with tempfile.TemporaryDirectory() as td:
                    out = claude_hook.answer({'hook_event_name': 'UserPromptExpansion', 'command_name': cmd, 'command_args': raw_valid},
                                             td, {'LANG': 'en_US.UTF-8', 'CLAUDE_CODE_ENTRYPOINT': rng.choice(['cli', 'desktop'])}, fetch=fake_fetch)
                    payload = json.loads(out)
                    self.assertEqual(payload['decision'], 'block')
                    self.assertIs(payload['hookSpecificOutput']['suppressOriginalPrompt'], True)
                    self.assertIn('Codex', payload['reason'])

                    # Any argument or malformed type -> STILL blocks with suppressOriginalPrompt, never queries or leaks to model
                    bad_arg = rng.choice([False, 0, [], {}, 'zh', 'en', 'chat', 'monospace', '--layout chat', f'unknown-{rng.randint(1,999)}'])
                    bad_data = rng.choice(['', 'relative/path', td])
                    out2 = claude_hook.answer({'hook_event_name': 'UserPromptExpansion', 'command_name': cmd, 'command_args': bad_arg},
                                              bad_data, {'LANG': 'zh_CN.UTF-8'}, fetch=fake_fetch)
                    payload2 = json.loads(out2)
                    self.assertEqual(payload2['decision'], 'block')
                    self.assertIs(payload2['hookSpecificOutput']['suppressOriginalPrompt'], True)
                    self.assertEqual(payload2['reason'], '用法：/acc')

                # Unrelated commands / events always pass through with empty output
                other = claude_hook.answer({'hook_event_name': 'UserPromptExpansion', 'command_name': 'other', 'command_args': ''}, '/tmp', {}, fetch=fake_fetch)
                self.assertEqual(other, '')

            # SessionStart (hook configs before 3.0) prints nothing and runs nothing
            self.assertEqual(claude_hook.answer({'hook_event_name': 'SessionStart'}, '/tmp/aq-data', {}, fetch=fake_fetch), '')
        finally:
            sys.pycache_prefix, sys.dont_write_bytecode = saved_pyc


class PropAdapterTests(unittest.TestCase):
    """Module 8.1: unsafe cache folders never receive bytecode; only Swift leftovers are ever deleted."""

    def test_prop_unsafe_cache_never_written(self):
        if sys.platform != 'darwin':
            self.skipTest('macOS only')
        for kind in ('symlink_dir', 'group_writable_dir', 'world_writable_dir', 'file_as_dir', 'shared_parent'):
            with tempfile.TemporaryDirectory() as td:
                root = Path(td) / 'home'; root.mkdir(mode=0o700)
                cache = root / 'cache'
                if kind == 'symlink_dir':
                    real = root / 'real'; real.mkdir(mode=0o700); cache.symlink_to(real)
                elif kind == 'group_writable_dir':
                    cache.mkdir(mode=0o700); os.chmod(cache, 0o720)
                elif kind == 'world_writable_dir':
                    cache.mkdir(mode=0o700); os.chmod(cache, 0o702)
                elif kind == 'file_as_dir':
                    cache.write_text('not a dir')
                else:
                    os.chmod(root, 0o770)
                result = SimpleNamespace(stdout='report', stderr='', returncode=0)
                with mock.patch.object(ADAPTER.subprocess, 'run', return_value=result) as run:
                    self.assertEqual(ADAPTER.run_report(cache, ['en'], chinese=False), 'report')
                command = run.call_args.args[0]
                self.assertIn('-B', command, kind)
                self.assertFalse(any('pycache_prefix' in part for part in command), kind)
                self.assertFalse((cache / 'pycache').exists() if cache.is_dir() and not cache.is_symlink() else False, kind)
                if kind == 'symlink_dir':
                    self.assertEqual(list((root / 'real').iterdir()), [])

    def test_prop_remove_swift_cache_only_touches_swift_leftovers(self):
        rng = random.Random(SEED + 3)
        for _ in range(40):
            with tempfile.TemporaryDirectory() as td:
                cache = Path(td) / 'cache'; cache.mkdir(mode=0o700)
                outside = Path(td) / 'outside'; outside.mkdir()
                (outside / 'keep').write_text('keep')
                removed, kept = [], []
                for i in range(rng.randint(1, 12)):
                    kind = rng.choice(['hex_file', 'hex_dir', 'hex_link', 'short_hex', 'upper_hex', 'modules_dir', 'modules_link', 'other'])
                    name = f'{rng.getrandbits(256):064x}'
                    if kind == 'hex_file':
                        path = cache / name; path.write_bytes(b'old'); removed.append(path)
                    elif kind == 'hex_dir':
                        path = cache / name; path.mkdir(); kept.append(path)
                    elif kind == 'hex_link':
                        path = cache / name; path.symlink_to(outside / 'keep'); kept.append(path)
                    elif kind == 'short_hex':
                        path = cache / name[:63]; path.write_bytes(b'x'); kept.append(path)
                    elif kind == 'upper_hex':
                        path = cache / name.upper(); path.write_bytes(b'x'); kept.append(path)
                    elif kind == 'modules_dir' and not os.path.lexists(cache / 'swift-modules'):
                        path = cache / 'swift-modules'; (path / 'nested').mkdir(parents=True)
                        (path / 'nested' / 'x.pcm').write_bytes(b'x'); (path / 'link').symlink_to(outside); removed.append(path)
                    elif kind == 'modules_link' and not os.path.lexists(cache / 'swift-modules'):
                        path = cache / 'swift-modules'; path.symlink_to(outside); kept.append(path)
                    else:
                        path = cache / f'notes-{i}.txt'; path.write_text('keep'); kept.append(path)
                ADAPTER.remove_swift_cache(cache)
                for path in removed:
                    self.assertFalse(os.path.lexists(path), path.name)
                for path in kept:
                    self.assertTrue(os.path.lexists(path), path.name)
                self.assertTrue((outside / 'keep').exists())
        ADAPTER.remove_swift_cache(Path('/nonexistent/aq-cache'))  # missing folder: no error


class PropInstallerTests(unittest.TestCase):
    """Modules 8.6, 8.7, 8.8 + C2: Dry-run purity, APFS case safety, fault-injection rollback & version single-source."""

    def _snapshot(self, root: Path):
        items = []
        for p in sorted(root.rglob('*')):
            st = p.lstat()
            items.append((str(p.relative_to(root)), st.st_mode, st.st_size, p.is_symlink()))
        return items

    def test_prop_dry_run_never_mutates_home_and_quotes_spaces(self):
        rng = random.Random(SEED + 4)
        for target in install_agent_quota.TARGETS:
            with tempfile.TemporaryDirectory(prefix=f'aq dry {rng.randint(1,999)} ') as td:
                home = Path(td).resolve()
                before = self._snapshot(home)
                env = {'HOME': str(home), 'PATH': '/usr/bin:/bin'}
                proc = subprocess.run([sys.executable, '-B', str(ROOT / 'install_agent_quota.py'), '--target', target, '--dry-run'],
                                      env=env, capture_output=True, text=True, check=True)
                self.assertEqual(self._snapshot(home), before, f'dry-run mutated home for target={target}')
                if target == 'cli':
                    # CLI stdout + alias hint must survive shlex round-trip with spaces in HOME
                    self.assertEqual(shlex.split(proc.stdout.strip())[0],
                                     str(home / '.local' / 'share' / 'agent-quota' / 'cli' / build_support.VERSION / 'agent-quota'))
                    alias_line = [l for l in proc.stderr.splitlines() if l.startswith('alias agent-quota=')][0]
                    val = alias_line.split('=', 1)[1]
                    self.assertEqual(shlex.split(shlex.split(val)[0])[0],
                                     str(home / '.local' / 'share' / 'agent-quota' / 'cli' / build_support.VERSION / 'agent-quota'))

    def test_prop_update_binary_security_apfs_case_and_fault_rollback(self):
        # 1. APFS case-insensitive bypass guard (C2): ~/.Local/share/agent-quota/... must be rejected
        with tempfile.TemporaryDirectory() as td:
            home = Path(td).resolve()
            mixed = home / '.Local' / 'share' / 'agent-quota' / 'cli' / '1.0.0'
            mixed.mkdir(parents=True, mode=0o700)
            prog = mixed / 'agent-quota'
            prog.write_bytes(b'\xcf\xfa\xed\xfeAgent Quota')
            os.chmod(prog, 0o700)
            with mock.patch.object(Path, 'home', return_value=home):
                with self.assertRaises(SystemExit) as cm:
                    install_agent_quota.check_program(prog)
                self.assertIn('Versioned install', str(cm.exception))

        # 2. Unmarked script is NEVER executed; non-zero exit code rejected; >64MB rejected
        with tempfile.TemporaryDirectory() as td:
            home = Path(td).resolve()
            marker = home / 'ran'
            script = home / 'unmarked'
            script.write_text(f'#!/bin/sh\ntouch {shlex.quote(str(marker))}\necho "Agent Quota 1.0.0"\n')
            os.chmod(script, 0o700)
            self.assertIsNone(install_agent_quota.program_version(script))
            self.assertFalse(marker.exists(), 'unmarked script was executed!')

            fake_bin = home / 'nonzero'
            fake_bin.write_bytes(b'\xcf\xfa\xed\xfeAgent Quota')
            os.chmod(fake_bin, 0o700)
            with mock.patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess([], 1, 'Agent Quota 1.0.0\n', '')):
                self.assertIsNone(install_agent_quota.program_version(fake_bin))

        # 3. Exhaustive fault-injection on update_binary: zero orphan temp/backup, original preserved/restored
        for fail_point in ('chmod', 'link', 'replace', 'post_check', 'ok'):
            with tempfile.TemporaryDirectory() as td:
                home = Path(td).resolve()
                old_dir = home / 'bin'; old_dir.mkdir(mode=0o700)
                target = old_dir / 'agent-quota'
                target.write_bytes(b'\xcf\xfa\xed\xfeOLD_BIN_Agent Quota')
                os.chmod(target, 0o700)
                built_dir = home / '.local' / 'share' / 'agent-quota' / 'cli' / build_support.VERSION
                built_dir.mkdir(parents=True, mode=0o700)
                built = built_dir / 'agent-quota'
                built.write_bytes(b'\xcf\xfa\xed\xfeNEW_BIN_Agent Quota')
                os.chmod(built, 0o700)

                def fake_ver(p):
                    data = Path(p).read_bytes()
                    if b'OLD_BIN_' in data:
                        return '2.0.1'
                    if b'NEW_BIN_' in data or data.startswith(b'#!/usr/bin/python3 '):
                        return None if (fail_point == 'post_check' and Path(p) == target) else build_support.VERSION
                    return None

                real_chmod, real_link, real_replace = os.chmod, os.link, os.replace
                def wrap_chmod(p, m):
                    if fail_point == 'chmod' and '.agent-quota-' in str(p): raise OSError('injected chmod')
                    return real_chmod(p, m)
                def wrap_link(a, b):
                    if fail_point == 'link': raise OSError('injected link')
                    return real_link(a, b)
                def wrap_replace(a, b):
                    if fail_point == 'replace' and '.agent-quota-' in str(a): raise OSError('injected replace')
                    return real_replace(a, b)

                with mock.patch.object(Path, 'home', return_value=home), \
                     mock.patch.object(install_agent_quota, '_err'), \
                     mock.patch.object(install_agent_quota, 'program_version', side_effect=fake_ver), \
                     mock.patch.object(os, 'chmod', side_effect=wrap_chmod), \
                     mock.patch.object(os, 'link', side_effect=wrap_link), \
                     mock.patch.object(os, 'replace', side_effect=wrap_replace):
                    if fail_point == 'ok':
                        install_agent_quota.update_binary(target, dry_run=False)
                        self.assertTrue(target.read_bytes().startswith(b'#!/usr/bin/python3 -I -X utf8\n'))
                        self.assertIn(repr(str(built_dir)).encode(), target.read_bytes())
                        self.assertTrue((old_dir / 'agent-quota.v2.0.1').exists())
                    else:
                        with self.assertRaises((OSError, SystemExit)):
                            install_agent_quota.update_binary(target, dry_run=False)
                        self.assertIn(b'OLD_BIN_', target.read_bytes(), f'original corrupted on {fail_point}')
                        self.assertFalse((old_dir / 'agent-quota.v2.0.1').exists(), f'orphan backup leaked on {fail_point}')
                    temps = [p for p in old_dir.iterdir() if p.name.startswith('.agent-quota-')]
                    self.assertEqual(temps, [], f'temp stage leaked on {fail_point}')

    def test_prop_single_source_version_validation(self):
        rng = random.Random(SEED + 5)
        for bad_yaml in ('name: agent-quota\n', 'version: 1.0\n', 'version: 1.0.0\nversion: 2.0.0\n', f'version: v{rng.randint(1,9)}.0.0\n'):
            with tempfile.TemporaryDirectory() as td:
                d = Path(td)
                (d / 'plugin.yaml').write_text(bad_yaml)
                (d / 'build_support.py').write_bytes((ROOT / 'build_support.py').read_bytes())
                (d / 'agent_quota').mkdir()
                (d / 'agent_quota' / 'constants.py').write_bytes((ROOT / 'agent_quota' / 'constants.py').read_bytes())
                with self.assertRaises(ValueError):
                    import runpy
                    runpy.run_path(str(d / 'build_support.py'))

    def test_prop_launcher_path_injection_safety_ce10(self):
        rng = random.Random(SEED + 8)
        tricky = ['"""', "'''", '"', "'", '\\', '\n', '\r', ' + str(1/0) + ', '{}', '; import os', '$(id)']
        for _ in range(150):
            folder = '/tmp/aq-' + ''.join(rng.choice(tricky) for _ in range(rng.randint(1, 5)))
            src = build_support.PROGRAM.format(version=build_support.VERSION, folder=folder)
            tree = ast.parse(src)
            self.assertEqual(len(tree.body), 4, src)
            # Statement 2 must be sys.path.insert(0, <exact literal folder>)
            call = tree.body[1].value
            self.assertIsInstance(call, ast.Call)
            self.assertEqual(call.args[1].value, folder)


@unittest.skipUnless(sys.platform == 'darwin', 'macOS runtime')
class PropProgramTests(unittest.TestCase):
    """Modules 1, 6, 7 through the fixture program: language parity with the adapter, CLI grammar, MCP and config isolation."""

    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix='aq prop program ')
        cls.addClassCleanup(temp.cleanup)
        cls.folder = Path(temp.name).resolve()
        cls.binary = fixture_program(cls.folder / 'agent-quota')
        cls.env = {'HOME': str(cls.folder), 'TMPDIR': str(cls.folder), 'PATH': '/usr/bin:/bin', 'LANG': 'en_US.UTF-8'}
        # Fast minimal fixtures (including codex so CODEX_HOME config validation executes)
        for name, out in (
            ('claude', '{"num_turns":0,"local_command":"usage","result":"Current session: 10% used"}'),
            ('agy', '{"command":{"data":{"groups":[{"name":"Gemini Pro","buckets":[{"id":"a","window":"5h","remaining_fraction":0.8}]}]}}}'),
        ):
            p = cls.folder / name
            p.write_text(f"#!/bin/sh\nprintf '%s\\n' {shlex.quote(out)}\n")
            p.chmod(0o700)
        codex = cls.folder / 'codex'
        codex.write_text("#!/bin/sh\nprintf '{\"jsonrpc\":\"2.0\",\"id\":1,\"result\":{}}\\n{\"jsonrpc\":\"2.0\",\"id\":2,\"result\":{\"rateLimits\":{\"primary\":{\"usedPercent\":10,\"windowDurationMins\":300}}}}\\n'\n")
        codex.chmod(0o700)

    def test_prop_language_equivalence_adapter_vs_program(self):
        rng = random.Random(SEED + 6)
        samples = [
            ('zh', {'LANG': 'en_US.UTF-8'}), ('en', {'LC_ALL': 'zh_CN.UTF-8'}),
            ('zh-Hans', {'LANG': 'en_US.UTF-8'}), ('cmn', {'LANG': 'en_US.UTF-8'}), ('yue', {'LANG': 'en_US.UTF-8'}),
            ('auto', {'LANG': 'zh_CN.UTF-8'}), ('auto', {'LANG': 'en_US.UTF-8'}),
            ('und', {'LANG': 'zh_TW.UTF-8'}), (None, {'LC_ALL': 'C', 'LANG': 'zh_CN.UTF-8'}),
            (None, {'LC_ALL': 'UTF-8', 'LANG': 'zh_CN.UTF-8'}), (None, {'LANG': 'ja_JP.UTF-8'}),
            (None, {'LANG': ' zh '}), (None, {'LANG': ' \u3000zh\t '}),
        ]
        # Add 15 randomized valid combos
        for _ in range(15):
            pref = rng.choice([None, 'zh', 'en', 'zh-Hans', 'fr-FR', 'auto', 'und'])
            env_lang = rng.choice(['zh_CN.UTF-8', 'en_US.UTF-8', 'C', 'UTF-8', 'cmn_CN', 'de_DE'])
            samples.append((pref, {'LANG': env_lang}))
        for pref, overrides in samples:
            env = dict(self.env); env.update(overrides)
            py_lang = ADAPTER._language(pref, env)
            args = [str(self.binary), '--layout', 'monospace'] if pref is None else [str(self.binary), pref, '--layout', 'monospace']
            out = subprocess.check_output(args, env=env, text=True, timeout=10)
            program_lang = 'zh' if out.startswith('剩余额度') else 'en'
            self.assertEqual(program_lang, py_lang, f'Divergence for pref={pref!r} overrides={overrides!r}')

    def test_prop_cli_argument_grammar(self):
        valid = [
            ['--help'], ['-h'], ['--version'],
            ['zh', '--layout', 'chat'], ['--layout', 'monospace', 'en'], ['--layout', 'chat'],
        ]
        invalid = [
            ['--layout'], ['--layout', 'bogus'], ['--layout', 'chat', '--layout', 'monospace'],
            ['--version', '--layout', 'chat'], ['--help', '--layout', 'monospace'],
            ['zh', 'en'], ['--unknown'], ['zh\r\n'], ['123'],
        ]
        for args in valid:
            r = subprocess.run([str(self.binary), *args], env=self.env, capture_output=True, text=True, timeout=10)
            self.assertEqual(r.returncode, 0, f'valid rejected: {args} -> {r.stderr}')
        for args in invalid:
            r = subprocess.run([str(self.binary), *args], env=self.env, capture_output=True, text=True, timeout=10)
            self.assertEqual(r.returncode, 2, f'invalid accepted: {args} -> {r.stdout}')
            self.assertEqual(r.stdout, '')

    def test_prop_mcp_protocol_id_safety_secrets_and_sigpipe(self):
        rng = random.Random(SEED + 7)
        secret = f'SECRET_TOKEN_{rng.randint(100000, 999999)}'
        # Build a batch covering all historical MCP bugs (7.2-7.5 + C12/7.1A)
        nfc_id = 'e\u00e9'      # é (U+00E9)
        nfd_id = 'ee\u0301'     # e + U+0301
        lines = [
            '', '   ',                                                                                # blank lines ignored
            '{bad json',                                                                              # -32700
            json.dumps({'jsonrpc': '1.0', 'id': 1, 'method': 'ping'}),                                # -32600
            json.dumps({'jsonrpc': '2.0', 'id': True, 'method': 'ping'}),                             # CFBoolean ID -> -32600
            json.dumps({'jsonrpc': '2.0', 'id': False, 'method': 'ping'}),                            # CFBoolean ID -> -32600
            json.dumps({'jsonrpc': '2.0', 'id': 1.5, 'method': 'ping'}),                              # fractional -> -32600
            '{"jsonrpc":"2.0","id":1e16,"method":"ping"}',                                            # large exact integer -> OK (7.1A)
            '{"jsonrpc":"2.0","id":-0.0,"method":"ping"}',                                            # -0.0 -> 0 OK (7.1A)
            json.dumps({'jsonrpc': '2.0', 'id': nfc_id, 'method': 'ping'}, ensure_ascii=False),       # UTF-8 raw bytes (7.3)
            json.dumps({'jsonrpc': '2.0', 'id': nfd_id, 'method': 'ping'}, ensure_ascii=False),       # distinct raw bytes (7.3)
            json.dumps({'jsonrpc': '2.0', 'id': 10, 'method': 'ping', 'params': None}),               # null params OK
            json.dumps({'jsonrpc': '2.0', 'id': 11, 'method': 'ping', 'params': [1, 2]}),             # array params -> -32602
            json.dumps({'jsonrpc': '2.0', 'id': 12, 'method': 'no_such_method'}),                     # -32601
            json.dumps({'jsonrpc': '2.0', 'id': 13, 'method': 'tools/call', 'params': {'name': 'wrong'}}),  # -32602
            json.dumps({'jsonrpc': '2.0', 'id': 14, 'method': 'tools/call',
                        'params': {'name': 'acc_usage', 'arguments': {'language': secret}}}),         # isError=true, ZERO echo of secret!
            json.dumps({'jsonrpc': '2.0', 'id': 15, 'method': 'tools/call',
                        'params': {'name': 'acc_usage', 'arguments': {'extra': secret}}}),            # unknown key -> isError=true, ZERO echo!
        ]
        proc = subprocess.run([str(self.binary), '--mcp'], env=self.env, input='\n'.join(lines) + '\n',
                              capture_output=True, text=True, timeout=15, check=True)
        self.assertNotIn(secret, proc.stdout, 'MCP response echoed caller secret!')
        self.assertNotIn(secret, proc.stderr)
        resps = [json.loads(l) for l in proc.stdout.splitlines() if l.strip()]
        by_id = {}
        err_codes = []
        for r in resps:
            if 'error' in r and r['id'] is None:
                err_codes.append(r['error']['code'])
            else:
                by_id[repr(r['id'])] = r
        self.assertIn(-32700, err_codes)
        self.assertGreaterEqual(err_codes.count(-32600), 4)
        self.assertEqual(by_id[repr(10**16)]['result'], {})
        self.assertEqual(by_id[repr(0)]['result'], {})
        self.assertEqual(by_id[repr(nfc_id)]['result'], {})
        self.assertEqual(by_id[repr(nfd_id)]['result'], {})
        self.assertEqual(by_id['10']['result'], {})
        self.assertEqual(by_id['11']['error']['code'], -32602)
        self.assertEqual(by_id['12']['error']['code'], -32601)
        self.assertEqual(by_id['13']['error']['code'], -32602)
        self.assertIs(by_id['14']['result']['isError'], True)
        self.assertIs(by_id['15']['result']['isError'], True)

        # SIGPIPE resilience (7.5): closing stdout mid-stream exits cleanly without signal death
        p = subprocess.Popen([str(self.binary), '--mcp'], env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        p.stdout.close()
        with suppress(BrokenPipeError, OSError):
            p.stdin.write(b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n' * 20)
            p.stdin.close()
        rc = p.wait(timeout=10)
        self.assertEqual(rc, 0, f'MCP crashed on broken stdout pipe: rc={rc}')

    def test_prop_config_isolation_fail_closed(self):
        # 6.1: Unsafe CODEX_HOME & CLAUDE_CONFIG_DIR fail closed and name the variable
        with tempfile.TemporaryDirectory() as td:
            bad_gw = Path(td) / 'gw'; bad_gw.mkdir(mode=0o700); os.chmod(bad_gw, 0o770)
            for var, label in (('CODEX_HOME', 'Codex'), ('CLAUDE_CONFIG_DIR', 'Claude Code')):
                for bad_val in ('relative/dir', '/nonexistent/path/aq', str(bad_gw), f'{td}\x07bad'):
                    env = dict(self.env); env[var] = bad_val
                    out = subprocess.check_output([str(self.binary), 'en', '--layout', 'monospace'], env=env, text=True, timeout=10)
                    self.assertIn(f'Invalid or unsafe {var}', out, f'Failed to reject {var}={bad_val!r}: {out}')

    def test_prop_mcp_duplicate_args_limits_and_cancellation_ce12(self):
        rng = random.Random(SEED + 9)
        called = []
        sess = aq_mcp.Session('chat', lambda: called.append(1) or {})
        # CE-12: duplicate keys where first value is invalid must NEVER pass via last-wins shadowing
        bad_pairs = [
            b'"layout":"wide","layout":"chat"',
            b'"layout":"bad","layout":"monospace"',
            b'"language":"fr","language":"en"',
            b'"language":"zh\\n","language":"zh"',
            b'"extra":1,"layout":"chat"',
        ]
        for i in range(100):
            pair = rng.choice(bad_pairs)
            out = bytearray()
            sess._receive(b'{"jsonrpc":"2.0","id":' + str(i).encode() + b',"method":"tools/call","params":{"name":"acc_usage","arguments":{' + pair + b'}}}', out)
            reply = json.loads(out.decode())
            self.assertIs(reply['result']['isError'], True, pair)
            self.assertEqual(len(sess.pending), 0)
            self.assertEqual(called, [])
        # Pending cap (128), duplicate pending ID (-32600), and float-equivalent cancellation
        sess = aq_mcp.Session('chat', lambda: {})
        sess.flight = object()  # simulate an in-flight query without writing to real stdout fd 1
        out = bytearray()
        for i in range(1, 129):
            sess._receive(f'{{"jsonrpc":"2.0","id":{i},"method":"tools/call","params":{{"name":"acc_usage"}}}}'.encode(), out)
        self.assertEqual(len(sess.pending), 128)
        # Duplicate pending ID -> -32600
        dup_out = bytearray()
        sess._receive(b'{"jsonrpc":"2.0","id":1.0,"method":"tools/call","params":{"name":"acc_usage"}}', dup_out)
        self.assertEqual(json.loads(dup_out.decode())['error']['code'], -32600)
        # 129th pending request -> -32000
        cap_out = bytearray()
        sess._receive(b'{"jsonrpc":"2.0","id":999,"method":"tools/call","params":{"name":"acc_usage"}}', cap_out)
        self.assertEqual(json.loads(cap_out.decode())['error']['code'], -32000)
        # Cancel via float-equivalent requestId removes pending slot
        sess._receive(b'{"jsonrpc":"2.0","method":"notifications/cancelled","params":{"requestId":5.0}}', bytearray())
        self.assertEqual(len(sess.pending), 127)
        # An unexpected exception in fetch_report must still clear flight and pending instead of wedging the session
        boom = aq_mcp.Session('chat', lambda: (_ for _ in ()).throw(RuntimeError('boom')))
        written = []
        with mock.patch.object(aq_mcp, '_write', side_effect=written.append):
            boom.pending.append((('i', 1), b'1'))
            boom.flight = object()
            boom._run_flight()
        self.assertIsNone(boom.flight)
        self.assertEqual(boom.pending, [])
        self.assertEqual(len(written), 1)
        text = json.loads(written[0].decode())['result']['content'][0]['text']
        self.assertTrue('Query failed' in text or '查询失败' in text, text)

    def test_prop_bare_locale_utf8_and_pep538_isolation(self):
        rng = random.Random(SEED + 10)
        bare_locales = ['zh_CN', 'en_US', 'de_DE', 'ja_JP', 'fr_FR', 'C', 'POSIX']
        # 1. Bare locales without codeset must never crash agent-quota or claude_hook.py under /usr/bin/python3
        for _ in range(8):
            loc = rng.choice(bare_locales)
            env = {'HOME': str(self.folder), 'PATH': '/usr/bin:/bin', 'LANG': loc}
            ver = subprocess.run([str(ROOT / 'agent-quota'), '--version'], env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(ver.returncode, 0, f'LANG={loc}: {ver.stderr}')
            self.assertIn(build_support.VERSION, ver.stdout)
            hook = subprocess.run(['/usr/bin/python3', '-I', '-X', 'utf8', '-B', str(ROOT / 'claude_hook.py')],
                                  input='{"hook_event_name":"UserPromptExpansion","command_name":"other"}',
                                  env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(hook.returncode, 0, f'hook LANG={loc}: {hook.stderr}')
        # 2. PEP 538 LC_CTYPE=C.UTF-8 coercion must NOT leak into child CLIs when LC_CTYPE was unset
        with tempfile.TemporaryDirectory(prefix='aq-pep538-') as td:
            d = Path(td).resolve()
            prog = fixture_program(d / 'agent-quota')
            seen = d / 'seen_lc_ctype'
            agy = d / 'agy'
            agy.write_text(f"#!/bin/sh\nprintf '%s' \"${{LC_CTYPE-UNSET}}\" > {shlex.quote(str(seen))}\n"
                           "printf '{\"command\":{\"data\":{\"groups\":[{\"name\":\"Gemini Pro\",\"buckets\":[{\"id\":\"a\",\"window\":\"5h\",\"remaining_fraction\":0.5}]}]}}}\\n'\n")
            agy.chmod(0o700)
            env = {'HOME': str(d), 'TMPDIR': str(d), 'PATH': '/usr/bin:/bin', 'LANG': 'C'}
            subprocess.run([str(prog), 'en', '--layout', 'monospace'], env=env, capture_output=True, text=True, timeout=15, check=True)
            self.assertEqual(seen.read_text(), 'UNSET', 'PEP 538 LC_CTYPE leaked into child CLI!')

    def test_prop_child_closes_output_but_outlives_timeout(self):
        # v3.0.0 Fix: a child that closes stdout/stderr early MUST still be stopped at the deadline
        env = {'PATH': '/usr/bin:/bin'}
        # Case A: closes output early, exits before timeout -> succeeds with captured stdout
        res = aq_process.run_one_shot('/bin/sh', ['-c', 'printf ok; exec >&- 2>&-; sleep 0.05'], env, timeout=2.0)
        self.assertEqual(res.exit_code, 0)
        self.assertEqual(res.stdout, b'ok')
        # Case B: closes output early, ignores SIGTERM and sleeps past timeout -> must raise TIMEOUT promptly
        start = time.monotonic()
        with self.assertRaises(aq_process.ProcessRunnerError) as cm:
            aq_process.run_one_shot('/bin/sh', ['-c', "trap '' TERM; printf hi; exec >&- 2>&-; sleep 30"], env, timeout=0.3)
        elapsed = time.monotonic() - start
        self.assertEqual(cm.exception.reason, aq_process.TIMEOUT)
        self.assertLess(elapsed, 3.0, f'hung waiting for child after closed pipes: {elapsed:.2f}s')

    def test_prop_line_session_epipe_preserves_stderr_classification_ce22(self):
        # CE-22: when a child writes stderr and exits (closing stdin) before follow-up write,
        # EPIPE must still classify the drained stderr instead of discarding it as PROCESS_FAILED.
        env = {'PATH': '/usr/bin:/bin'}
        from agent_quota import models as aq_models
        cases = [
            ('Error: not logged in', aq_models.AUTH_REQUIRED),
            ('dial tcp: connection refused', aq_models.NETWORK_FAILURE),
            ('context deadline exceeded', aq_models.TIMEOUT),
            ('', aq_models.PROCESS_FAILED),
        ]
        for msg, expected in cases:
            script = f"printf 'init\\n'; printf '%s\\n' {shlex.quote(msg)} >&2; exit 1"

            def on_line(_line, _eof, write):
                time.sleep(0.05)  # guarantee child has exited and closed stdin so write hits EPIPE
                write(b'follow-up\n')
                return None

            with self.assertRaises(aq_models.ProviderError) as cm:
                aq_process.run_line_session('/bin/sh', ['-c', script], env, 5.0, 4096, 65536, 50, b'hi\n', on_line)
            self.assertEqual(cm.exception.kind, expected, repr(msg))


if __name__ == '__main__':
    unittest.main()
