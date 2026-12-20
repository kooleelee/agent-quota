"""No real profiles or app configuration. Run from the repository root: python3 -B -m unittest discover -v -s Tests"""
from pathlib import Path
import json, os, subprocess, sys, tempfile, unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from build_support import VERSION, update_examples


@unittest.skipUnless(sys.platform == "darwin", "macOS installer")
class InstallTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='agent quota ')
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.dest = self.home/'.local/share/agent-quota'
        # Fail on any accidental invocation of a client, even for discovery.
        for name in ('hermes','codex','claude','agy'):
            stub = self.home/name
            stub.write_text('#!/bin/sh\ntouch "$HOME/called"\nexit 1\n')
            stub.chmod(0o700)
        for file in ('.hermes/config.yaml','.openmausbot/config.json'):
            target = self.home/file
            target.parent.mkdir(); target.write_text('preserve')
        self.before = self.snapshot()

    def snapshot(self):
        return {str(x.relative_to(self.home)):x.read_bytes() if x.is_file() else None
                for x in self.home.rglob('*') if self.dest not in x.parents and x.name not in ('.local','share','agent-quota')}

    def tearDown(self):
        self.assertEqual(self.snapshot(),self.before)

    def invoke(self,*args):
        env = dict(HOME=str(self.home), HERMES_HOME=str(self.home/'.hermes'),
                   PATH=str(self.home)+':/usr/bin:/bin',TMPDIR=tempfile.gettempdir())
        return subprocess.run(['/bin/bash',str(ROOT/'install.command'),*args],env=env,
                              capture_output=True,text=True,timeout=120)

    def test_release_metadata(self):
        from agent_quota import constants
        self.assertEqual(constants.VERSION, VERSION)
        self.assertIn('version: '+VERSION,(ROOT/'plugin.yaml').read_text().splitlines())
        for doc in ('README.md','README.en.md'):
            text = (ROOT/doc).read_text()
            self.assertIn(f'`v{VERSION}` · ',text)
            self.assertEqual(update_examples(text),text)

    def test_manifest_controls_installer(self):
        import shutil
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            for name in ('install_agent_quota.py','install.command','build_support.py','agent-quota'):
                shutil.copyfile(ROOT/name,p/name)
            shutil.copytree(ROOT/'agent_quota',p/'agent_quota',ignore=shutil.ignore_patterns('__pycache__'))
            (p/'plugin.yaml').write_text('version: 99.0.1\n')
            command = ['/bin/bash',p/'install.command','--target','cli','--dry-run']
            env = dict(HOME=str(self.home),PATH='/usr/bin:/bin')
            self.assertIn('/cli/99.0.1/',subprocess.check_output(command,env=env,text=True,stderr=subprocess.PIPE))
            (p/'plugin.yaml').write_text('version: ../bad')
            self.assertNotEqual(subprocess.run(command,env=env,capture_output=True).returncode,0)

    def test_no_arguments_shows_terminal_help(self):
        p = self.invoke()
        self.assertEqual(p.returncode, 2)
        self.assertIn('bash install.command --target cli --dry-run', p.stderr)
        self.assertNotIn('install_agent_quota.py', p.stderr)
        self.assertFalse(self.dest.exists())

    def test_starts_under_locales_without_a_codeset(self):
        # Python 3.9 stops before running any code under LANG=zh_CN unless it runs with -X utf8.
        for lang in ('zh_CN', 'en_US', 'C'):
            env = dict(HOME=str(self.home), PATH='/usr/bin:/bin', LANG=lang)
            p = subprocess.run(['/bin/bash', str(ROOT/'install.command'), '--target', 'cli', '--dry-run'], env=env,
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn('/cli/'+VERSION+'/agent-quota', p.stdout)

    def test_ambiguous(self):
        for args in [(),('--mcp',),('--target','../hermes'),('--target','unknown'),
                     ('--target','openmausbot','--target','hermes'),('--target','cli','--force')]:
            p=self.invoke(*args)
            self.assertNotEqual(p.returncode,0)
            self.assertFalse(self.dest.exists())
            self.assertEqual(self.snapshot(),self.before)

    def test_preview_conflicts(self):
        folder = self.dest/'cli'/VERSION
        folder.mkdir(parents=True)
        for name in ('agent-quota', 'acc'):
            existing = folder/name
            existing.write_text('keep')
            for extra in (['--dry-run'], []):
                p = self.invoke('--target', 'cli', *extra)
                self.assertNotEqual(p.returncode, 0, p.stderr)
                self.assertIn(str(existing), p.stderr)
                self.assertEqual(p.stdout, '')
                self.assertEqual(existing.read_text(), 'keep')
                self.assertEqual(list(folder.iterdir()), [existing])
            existing.unlink()
        (folder/'acc').symlink_to('missing')
        self.assertNotEqual(self.invoke('--target', 'cli', '--dry-run').returncode, 0)
        self.assertTrue((folder/'acc').is_symlink())

    def test_preview_rejects_unsafe_path(self):
        other = self.dest/'other'
        other.mkdir(parents=True)
        (self.dest/'cli').symlink_to(other)
        p = self.invoke('--target', 'cli', '--dry-run')
        self.assertNotEqual(p.returncode, 0)
        self.assertEqual(p.stdout, '')
        self.assertEqual(list(other.iterdir()), [])

    def test_previous_release(self):
        old = self.dest/'cli/2.0.1/acc'
        newer = self.dest/'cli/10.0.0/agent-quota'
        for path in (old, newer):
            path.parent.mkdir(parents=True)
            path.write_text('keep')
        preview = self.invoke('--target','cli','--dry-run')
        self.assertEqual(preview.returncode,0,preview.stderr)
        self.assertIn(str(old),preview.stderr)
        self.assertIn(str(newer),preview.stderr)
        self.assertLess(preview.stderr.index(str(old)), preview.stderr.index(str(newer)))
        self.assertNotIn(str(old),preview.stdout)
        self.assertNotIn(str(old),self.invoke('--target','cursor','--dry-run').stderr)
        self.assertFalse((self.dest/f'cli/{VERSION}').exists())
        self.assertEqual(old.read_text(),'keep')
        self.assertEqual(newer.read_text(),'keep')

    def test_previous_filename(self):
        old = self.dest/f'cli/{VERSION}/acc'
        old.parent.mkdir(parents=True)
        old.write_text('keep')
        self.assertNotEqual(self.invoke('--target','cli').returncode,0)
        self.assertEqual(old.read_text(),'keep')
        self.assertFalse((old.parent/'agent-quota').exists())

    def test_scope(self):
        p = self.invoke('--target','claude-code','--dry-run')
        self.assertIn('--scope local acc', p.stdout)
        self.assertIn('target project', p.stderr)

    def test_install_layout(self):
        import install_agent_quota as installer
        from unittest.mock import patch
        with patch.dict(os.environ, HOME=str(self.home)):
            for client, version in (('cli','1.0.0'), ('cli','1.0.1'), ('mcp','1.0.1')):
                binary = self.dest/client/version/'agent-quota'
                installer.install(binary)
                folder = binary.parent
                self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
                self.assertEqual(binary.stat().st_mode & 0o777, 0o700)
                self.assertEqual((folder/'agent_quota'/'cli.py').stat().st_mode & 0o777, 0o600)
                pycache = folder/'agent_quota'/'__pycache__'
                self.assertEqual(pycache.stat().st_mode & 0o777, 0o700)
                pycs = list(pycache.glob('cli.*.pyc'))
                self.assertTrue(pycs, 'not precompiled')
                self.assertEqual(pycs[0].stat().st_mode & 0o777, 0o600)
                self.assertEqual(sorted(x.name for x in folder.iterdir()), ['agent-quota', 'agent_quota'])
                self.assertEqual([x.name for x in folder.parent.iterdir() if x.name.startswith('.')], [])
            self.assertEqual(subprocess.check_output([binary, '--version'], text=True), f'Agent Quota {VERSION}\n')

    def test_install_failure_leaves_nothing(self):
        import install_agent_quota as installer
        from unittest.mock import patch
        dest = self.dest/'cli'/installer.VERSION/'agent-quota'
        with patch.dict(os.environ, HOME=str(self.home)), \
                patch.dict(installer.build, copy_program=lambda folder: (_ for _ in ()).throw(OSError('disk full'))):
            for existing in (False, True):
                if existing:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                with self.assertRaises(OSError):
                    installer.install(dest)
                self.assertFalse(dest.parent.exists())
                self.assertEqual(list(dest.parent.parent.iterdir()), [])

    def test_plans(self):
        for target in ['openmausbot','claude-desktop','cursor','vscode','codex','claude-code','mcp','cli','hermes']:
            p=self.invoke('--target',target,'--dry-run')
            self.assertEqual(p.returncode,0,p.stderr)
            self.assertIn(target,p.stderr)
            self.assertFalse(self.dest.exists())
        self.assertIn('hermes plugins install',self.invoke('--target','hermes').stdout)
        self.assertFalse(self.dest.exists())

    def test_mcp_layout(self):
        for target in ('openmausbot','cursor','claude-desktop','mcp'):
            entry = json.loads(self.invoke('--target',target,'--dry-run').stdout)['mcpServers']['acc']
            expected = ['--mcp','--layout','monospace'] if target == 'openmausbot' else ['--mcp']
            self.assertEqual(entry['args'], expected)

    def test_hints(self):
        for target,hint in [('cli','alias agent-quota='),('codex','Review'),('openmausbot','acc_usage')]:
            p=self.invoke('--target',target,'--dry-run')
            self.assertIn('After installation only',p.stderr)
            self.assertIn(hint,p.stderr)
            self.assertNotIn(hint,p.stdout)
            if target == 'openmausbot':
                self.assertIn('acc',json.loads(p.stdout)['mcpServers'])
            if target == 'cli':
                alias=next(line for line in p.stderr.splitlines() if line.startswith('alias agent-quota='))
                binary = self.dest/f'cli/{VERSION}/agent-quota'
                binary.parent.mkdir(parents=True)
                binary.write_text('#!/bin/sh\nprintf "%s" "$0"\n')
                binary.chmod(0o700)
                example = f'''alias agent-quota='"$HOME/.local/share/agent-quota/cli/{VERSION}/agent-quota"' '''.rstrip()
                for doc in ('README.md', 'README.en.md'):
                    self.assertIn(example, (ROOT/doc).read_text().splitlines())
                for shortcut in (alias, example):
                    result = subprocess.check_output(['/bin/bash', '-O', 'expand_aliases', '-c', shortcut+'\nagent-quota --version'],
                                                     env={'HOME': str(self.home)}, text=True)
                    self.assertEqual(result, str(binary))

    def test_existing(self):
        b=self.dest/f'openmausbot/{VERSION}/agent-quota'
        b.parent.mkdir(parents=True);b.write_text('keep')
        self.assertNotEqual(self.invoke('--target','openmausbot').returncode,0)
        self.assertEqual(b.read_text(),'keep')

    def test_link(self):
        self.dest.parent.mkdir(parents=True); self.dest.symlink_to(self.home/'.hermes')
        self.assertNotEqual(self.invoke('--target','cli').returncode,0)
    def test_install(self):
        old = self.dest/'openmausbot/2.0.1/acc'
        old.parent.mkdir(parents=True)
        old.write_text('keep')
        p=self.invoke('--target','openmausbot')
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertIn('acc_usage',p.stderr)
        self.assertIn(str(old),p.stderr)
        self.assertEqual(old.read_text(),'keep')
        entry=json.loads(p.stdout)['mcpServers']['acc']
        self.assertEqual(entry['args'],['--mcp','--layout','monospace'])
        binary=self.dest/f'openmausbot/{VERSION}/agent-quota'
        self.assertEqual(Path(entry['command']),binary)
        requests = [{'jsonrpc':'2.0','id':1,'method':'tools/list'}]
        for bad in ({'layout':'wide'}, {'layout':'monospace'}, {'language':'en'}, {'extra':1}):
            requests.append({'jsonrpc':'2.0','id':len(requests)+1,'method':'tools/call',
                             'params':{'name':'acc_usage','arguments':bad}})
        payload = ''.join(json.dumps(request)+'\n' for request in requests)
        replies = subprocess.check_output([binary,*entry['args']],input=payload,text=True,timeout=5)
        results = [json.loads(line) for line in replies.splitlines()]
        self.assertEqual(len(results),len(requests))
        tool = results[0]['result']['tools'][0]
        self.assertEqual(tool['inputSchema']['properties'], {})
        self.assertIs(tool['inputSchema']['additionalProperties'], False)
        self.assertIn('plain code block', tool['description'])
        for result in results[1:]:
            self.assertNotIn('error', result)
            self.assertIs(result['result']['isError'], True)
            self.assertIn('no arguments', result['result']['content'][0]['text'])
        self.assertEqual(subprocess.check_output([binary,'--version'],text=True).strip(),f'Agent Quota {VERSION}')
        self.assertIn('agent-quota [zh|en] [--layout chat|monospace]',subprocess.check_output([binary,'--help'],text=True))
        self.assertEqual(subprocess.run([binary,'--oops'],capture_output=True).returncode,2)
        self.assertFalse((self.dest/'hermes').exists())
        # Installing the same version again reuses the program and prints the same entry.
        before = binary.stat()
        again = self.invoke('--target','openmausbot')
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn('Already installed', again.stderr)
        self.assertEqual(json.loads(again.stdout), json.loads(p.stdout))
        self.assertTrue(os.path.samestat(before, binary.stat()))

    def test_update_binary(self):
        # An older program (a stand-in for a Swift build) is replaced by a launcher for cli/<version>.
        legacy = self.home/'.hermes'/'bin'/'agent-quota'
        legacy.parent.mkdir(mode=0o700)
        old = '#!/usr/bin/python3 -I -X utf8\n# Agent Quota\nprint("Agent Quota 2.0.1")\n'
        legacy.write_text(old); legacy.chmod(0o700)
        p = self.invoke('--update-binary', str(legacy))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn(f'2.0.1 → {VERSION}', p.stderr)
        backup = legacy.with_name('agent-quota.v2.0.1')
        self.assertEqual(backup.read_text(), old)
        self.assertEqual(subprocess.check_output([legacy, '--version'], text=True), f'Agent Quota {VERSION}\n')
        self.assertIn(str(self.dest/'cli'/VERSION), legacy.read_text())
        # Now current: left alone.
        p = self.invoke('--update-binary', str(legacy))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn(f'Already {VERSION}', p.stderr)
        self.assertEqual(sorted(x.name for x in legacy.parent.iterdir()), ['agent-quota', 'agent-quota.v2.0.1'])
        for path in (legacy, backup):
            path.unlink()
        legacy.parent.rmdir()


@unittest.skipUnless(sys.platform == "darwin", "macOS installer")
class UpdateBinaryTests(unittest.TestCase):
    """In-place update of a legacy program, with version checks and the installation stubbed."""
    OLD = b'\xcf\xfa\xed\xfe old Agent Quota'
    NEW = b'\xcf\xfa\xed\xfe new Agent Quota'

    def setUp(self):
        import importlib.util
        from unittest.mock import patch
        temp = tempfile.TemporaryDirectory(prefix='agent quota ')
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.home.chmod(0o700)
        override = patch.dict(os.environ, {'HOME': str(self.home)})
        override.start(); self.addCleanup(override.stop)
        spec = importlib.util.spec_from_file_location('installer_under_test', ROOT/'install_agent_quota.py')
        self.installer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.installer)
        self.messages = []
        err_override = patch.object(self.installer, '_err', self.messages.append)
        err_override.start(); self.addCleanup(err_override.stop)
        self.program = self.home/'.hermes'/'bin'/'agent-quota'
        self.program.parent.mkdir(parents=True, mode=0o700)
        (self.home/'.hermes').chmod(0o700)
        self.program.write_bytes(self.OLD); self.program.chmod(0o700)
        self.built = self.home/'.local/share/agent-quota/cli'/VERSION/'agent-quota'
        self.installs = []

    def fake_install(self, binary):
        self.installs.append(binary)
        binary.parent.mkdir(parents=True, mode=0o700)
        binary.write_bytes(self.NEW); binary.chmod(0o700)

    def versions(self, after_update=VERSION):
        def version(path):
            data = Path(path).read_bytes()
            return '2.0.1' if data == self.OLD else after_update if data == self.NEW or data.startswith(b'#!/usr/bin/python3 ') else None
        return version

    def assert_launcher(self):
        text = self.program.read_text()
        self.assertTrue(text.startswith('#!/usr/bin/python3 -I -X utf8\n'), text)
        self.assertIn(repr(str(self.built.parent)), text)

    def update(self, path=None, dry_run=False, after_update=VERSION):
        from unittest.mock import patch
        with patch.object(self.installer, 'install', self.fake_install), \
             patch.object(self.installer, 'program_version', side_effect=self.versions(after_update)):
            self.installer.update_binary(path or self.program, dry_run=dry_run)

    def test_updates_in_place_with_backup(self):
        self.update()
        backup = self.program.with_name('agent-quota.v2.0.1')
        self.assertEqual(backup.read_bytes(), self.OLD)
        self.assert_launcher()
        self.assertEqual(self.program.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.installs, [self.built])
        self.assertEqual(sorted(x.name for x in self.program.parent.iterdir()),
                         ['agent-quota', 'agent-quota.v2.0.1'])
        self.update()  # Now current: nothing changes and no second backup.
        self.assertEqual(self.installs, [self.built])
        self.assertTrue(any(f'2.0.1 → {VERSION}' in m for m in self.messages))
        self.assertTrue(any(f'Already {VERSION}' in m for m in self.messages))

    def test_reuses_existing_build(self):
        self.fake_install(self.built)
        self.installs.clear()
        self.update()
        self.assertEqual(self.installs, [])
        self.assert_launcher()

    def test_failed_check_restores(self):
        with self.assertRaises(SystemExit):
            self.update(after_update='0.0.0')
        self.assertEqual(self.program.read_bytes(), self.OLD)
        self.assertEqual(sorted(x.name for x in self.program.parent.iterdir()), ['agent-quota'])

    def test_refuses_unsafe_existing_build(self):
        self.fake_install(self.built)
        self.built.chmod(0o720)  # Writable by others: never copied over the user's program.
        self.installs.clear()
        with self.assertRaises(SystemExit):
            self.update()
        self.assertEqual((self.program.read_bytes(), self.installs), (self.OLD, []))

    def test_failed_replace_removes_backup(self):
        from unittest.mock import patch
        with patch.object(self.installer.os, 'replace', side_effect=OSError('disk full')), \
                self.assertRaises(OSError):
            self.update()
        self.assertEqual(self.program.read_bytes(), self.OLD)
        self.assertEqual(self.program.stat().st_nlink, 1)
        self.assertEqual(sorted(x.name for x in self.program.parent.iterdir()), ['agent-quota'])
        self.update()  # A retry is not blocked by a leftover backup.
        self.assert_launcher()

    def test_dry_run_changes_nothing(self):
        self.update(dry_run=True)
        self.assertEqual((self.program.read_bytes(), self.installs), (self.OLD, []))
        self.assertFalse((self.home/'.local').exists())

    def test_refusals(self):
        backup = self.program.with_name('agent-quota.v2.0.1')
        backup.write_bytes(b'other')
        with self.assertRaises(SystemExit):
            self.update()
        backup.unlink()
        link = self.program.with_name('link'); link.symlink_to(self.program)
        managed = self.home/'.local/share/agent-quota/cli/2.0.1/agent-quota'
        managed.parent.mkdir(parents=True); managed.write_bytes(self.OLD); managed.chmod(0o700)
        outside = Path(tempfile.gettempdir())/'agent-quota-outside'
        dotdot = self.home/'.hermes'/'..'/'.local/share/agent-quota/cli/2.0.1/agent-quota'
        for path in (Path('relative/agent-quota'), link, managed, dotdot, outside, self.home/'missing'):
            with self.assertRaises(SystemExit, msg=str(path)):
                self.update(path)
        self.program.chmod(0o720)
        with self.assertRaises(SystemExit):
            self.update()
        self.program.chmod(0o100)  # Execute-only / unreadable: must return None cleanly, not raise PermissionError
        self.assertIsNone(self.installer.program_version(self.program))
        self.program.chmod(0o700)
        self.assertEqual((self.program.read_bytes(), self.installs), (self.OLD, []))

    def test_never_runs_unmarked_files(self):
        marker = self.home/'ran'
        script = self.program.with_name('script')
        # Bytes, not text: a str would be UTF-8 encoded and lose the Mach-O magic number.
        for body in (f'#!/bin/sh\ntouch {marker}\necho Agent Quota 9.9.9\n'.encode(), b'\xcf\xfa\xed\xfe no marker',
                     f'#!/usr/bin/python3 -I\nopen({str(marker)!r}, "w")\n'.encode()):
            script.write_bytes(body); script.chmod(0o700)
            self.assertIsNone(self.installer.program_version(script))
            with self.assertRaises(SystemExit):
                self.installer.update_binary(script, dry_run=False)
        self.assertFalse(marker.exists())


if __name__ == '__main__':
    unittest.main()
