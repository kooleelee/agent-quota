"""No real profiles or app configuration. Run with python3 -B test_install.py."""
from pathlib import Path
import json, os, subprocess, tempfile, unittest

ROOT = Path(__file__).resolve().parent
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
                              capture_output=True,text=True,timeout=100)

    def test_ambiguous(self):
        for args in [(),('--mcp',),('--target','../hermes'),('--target','unknown'),
                     ('--target','openmausbot','--target','hermes'),('--target','cli','--force')]:
            p=self.invoke(*args)
            self.assertNotEqual(p.returncode,0)
            self.assertFalse(self.dest.exists())
            self.assertEqual(self.snapshot(),self.before)

    def test_plans(self):
        for target in ['openmausbot','claude-desktop','cursor','vscode','codex','claude-code','mcp','cli','hermes']:
            p=self.invoke('--target',target,'--dry-run')
            self.assertEqual(p.returncode,0,p.stderr)
            self.assertIn(target,p.stderr)
            self.assertFalse(self.dest.exists())
        self.assertIn('hermes plugins install',self.invoke('--target','hermes').stdout)
        self.assertFalse(self.dest.exists())

    def test_hints(self):
        for target,hint in [('cli','alias acc='),('codex','Review'),('openmausbot','acc_usage')]:
            p=self.invoke('--target',target,'--dry-run')
            self.assertIn('After installation only',p.stderr)
            self.assertIn(hint,p.stderr)
            self.assertNotIn(hint,p.stdout)
            if target == 'openmausbot':
                self.assertIn('acc',json.loads(p.stdout)['mcpServers'])
            if target == 'cli':
                alias=next(line for line in p.stderr.splitlines() if line.startswith('alias acc='))
                binary = self.dest/'cli/2.0.0/acc'
                binary.parent.mkdir(parents=True)
                binary.write_text('#!/bin/sh\nprintf "%s" "$0"\n')
                binary.chmod(0o700)
                example = '''alias acc='"$HOME/.local/share/agent-quota/cli/2.0.0/acc"' '''.rstrip()
                for doc in ('README.md', 'README.en.md'):
                    self.assertIn(example, (ROOT/doc).read_text().splitlines())
                for shortcut in (alias, example):
                    result = subprocess.check_output(['/bin/bash', '-O', 'expand_aliases', '-c', shortcut+'\nacc --version'],
                                                     env={'HOME': str(self.home)}, text=True)
                    self.assertEqual(result, str(binary))

    def test_existing(self):
        b=self.dest/'openmausbot/2.0.0/acc'
        b.parent.mkdir(parents=True);b.write_text('keep')
        self.assertNotEqual(self.invoke('--target','openmausbot').returncode,0)
        self.assertEqual(b.read_text(),'keep')

    def test_link(self):
        self.dest.parent.mkdir(parents=True); self.dest.symlink_to(self.home/'.hermes')
        self.assertNotEqual(self.invoke('--target','cli').returncode,0)
    @unittest.skipUnless(os.environ.get('ACC_BUILD_TEST') == '1','set ACC_BUILD_TEST=1 for real Swift build')
    def test_build(self):
        p=self.invoke('--target','openmausbot')
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertIn('acc_usage',p.stderr)
        entry=json.loads(p.stdout)['mcpServers']['acc']
        self.assertEqual(entry['args'],['--mcp'])
        binary=self.dest/'openmausbot/2.0.0/acc'
        self.assertEqual(Path(entry['command']),binary)
        self.assertEqual(subprocess.check_output([binary,'--version'],text=True).strip(),'Agent Quota 2.0.0')
        self.assertIn('zh | en',subprocess.check_output([binary,'--help'],text=True))
        self.assertEqual(subprocess.run([binary,'--oops'],capture_output=True).returncode,2)
        self.assertFalse((self.dest/'hermes').exists())
        self.assertNotEqual(self.invoke('--target','openmausbot').returncode,0)