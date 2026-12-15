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
                              capture_output=True,text=True,timeout=180)

    def test_release_metadata(self):
        from install_agent_quota import VERSION
        self.assertIn('version: '+VERSION,(ROOT/'plugin.yaml').read_text().splitlines())
        self.assertIn(f'static let version = "{VERSION}"',(ROOT/'AgentQuota.swift').read_text())
        for doc in ('README.md','README.en.md'):
            self.assertIn('/releases/tag/v'+VERSION,(ROOT/doc).read_text())

    def test_ambiguous(self):
        for args in [(),('--mcp',),('--target','../hermes'),('--target','unknown'),
                     ('--target','openmausbot','--target','hermes'),('--target','cli','--force')]:
            p=self.invoke(*args)
            self.assertNotEqual(p.returncode,0)
            self.assertFalse(self.dest.exists())
            self.assertEqual(self.snapshot(),self.before)

    def test_previous_release(self):
        old = self.dest/'cli/2.0.1/acc'
        old.parent.mkdir(parents=True)
        old.write_text('keep')
        preview = self.invoke('--target','cli','--dry-run')
        self.assertEqual(preview.returncode,0,preview.stderr)
        self.assertIn(str(old),preview.stderr)
        self.assertNotIn(str(old),preview.stdout)
        self.assertNotIn(str(old),self.invoke('--target','cursor','--dry-run').stderr)
        self.assertFalse((self.dest/'cli/2.0.2').exists())
        self.assertEqual(old.read_text(),'keep')

    def test_previous_filename(self):
        old = self.dest/'cli/2.0.2/acc'
        old.parent.mkdir(parents=True)
        old.write_text('keep')
        self.assertNotEqual(self.invoke('--target','cli').returncode,0)
        self.assertEqual(old.read_text(),'keep')
        self.assertFalse((old.parent/'agent-quota').exists())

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
                binary = self.dest/'cli/2.0.2/agent-quota'
                binary.parent.mkdir(parents=True)
                binary.write_text('#!/bin/sh\nprintf "%s" "$0"\n')
                binary.chmod(0o700)
                example = '''alias agent-quota='"$HOME/.local/share/agent-quota/cli/2.0.2/agent-quota"' '''.rstrip()
                for doc in ('README.md', 'README.en.md'):
                    self.assertIn(example, (ROOT/doc).read_text().splitlines())
                for shortcut in (alias, example):
                    result = subprocess.check_output(['/bin/bash', '-O', 'expand_aliases', '-c', shortcut+'\nagent-quota --version'],
                                                     env={'HOME': str(self.home)}, text=True)
                    self.assertEqual(result, str(binary))

    def test_existing(self):
        b=self.dest/'openmausbot/2.0.2/agent-quota'
        b.parent.mkdir(parents=True);b.write_text('keep')
        self.assertNotEqual(self.invoke('--target','openmausbot').returncode,0)
        self.assertEqual(b.read_text(),'keep')

    def test_link(self):
        self.dest.parent.mkdir(parents=True); self.dest.symlink_to(self.home/'.hermes')
        self.assertNotEqual(self.invoke('--target','cli').returncode,0)
    @unittest.skipUnless(os.environ.get('AGENT_QUOTA_BUILD_TEST', os.environ.get('ACC_BUILD_TEST')) == '1','set AGENT_QUOTA_BUILD_TEST=1 for real Swift build')
    def test_build(self):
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
        binary=self.dest/'openmausbot/2.0.2/agent-quota'
        self.assertEqual(Path(entry['command']),binary)
        requests = [{'jsonrpc':'2.0','id':1,'method':'tools/list'}]
        for bad in ('wide', None, 1, ['chat']):
            requests.append({'jsonrpc':'2.0','id':len(requests)+1,'method':'tools/call',
                             'params':{'name':'acc_usage','arguments':{'layout':bad}}})
        payload = ''.join(json.dumps(request)+'\n' for request in requests)
        replies = subprocess.check_output([binary,*entry['args']],input=payload,text=True,timeout=5)
        results = [json.loads(line) for line in replies.splitlines()]
        self.assertEqual(len(results),len(requests))
        schema = results[0]['result']['tools'][0]['inputSchema']
        self.assertEqual(schema['properties']['layout']['default'],'monospace')
        for result in results[1:]:
            self.assertEqual(result['error']['code'],-32602)
        self.assertEqual(subprocess.check_output([binary,'--version'],text=True).strip(),'Agent Quota 2.0.2')
        self.assertIn('agent-quota [zh | en',subprocess.check_output([binary,'--help'],text=True))
        self.assertEqual(subprocess.run([binary,'--oops'],capture_output=True).returncode,2)
        self.assertFalse((self.dest/'hermes').exists())
        self.assertNotEqual(self.invoke('--target','openmausbot').returncode,0)


if __name__ == '__main__':
    unittest.main()
