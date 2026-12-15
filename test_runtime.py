"""Offline CLI/MCP integration. The fixture build never searches for installed CLIs."""
import json
import os
import shlex
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent


class RuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix='quota offline ')
        cls.addClassCleanup(temp.cleanup)
        cls.folder = Path(temp.name).resolve()
        cls.binary = cls.folder/'agent-quota'
        cls.env = dict(HOME=str(cls.folder), TMPDIR=str(cls.folder), PATH='/usr/bin:/bin', LANG='en_US.UTF-8')
        sources = sorted((ROOT/'Core').glob('*.swift')) + [ROOT/x for x in ('Format.swift','MCP.swift','AgentQuota.swift')]
        subprocess.run(['/usr/bin/xcrun','swiftc','-swift-version','6','-D','QUOTA_FIXTURES',
                        *sources,'-o',cls.binary], check=True, timeout=180)
        # Fail before the first query if this isn't the offline binary.
        version = subprocess.check_output([cls.binary,'--version'],env=cls.env,text=True)
        if '[offline]' not in version:
            raise RuntimeError('Expected offline build')

    def setUp(self):
        self.log = self.folder/'calls'
        self.log.write_text('')
        self.fixture('claude', '{"num_turns":0,"local_command":"usage","result":"Current session: 3% used"}')
        self.fixture('agy', '{"command":{"data":{"groups":[{"name":"Gemini","buckets":[{"id":"a","window":"daily","remaining_fraction":0.7}]}]}}}')

    def fixture(self, name, output, status=0):
        stub = self.folder/name
        stub.write_text(r'''#!/bin/sh
cd "$(dirname "$0")" || exit 1
printf '%s %s\n' "$1" "$2" >> calls
if [ "$1" = auth ]; then
    printf '%s\n' '{"loggedIn":false}'
    exit 0
fi
printf '%s\n' OUTPUT
exit STATUS
'''.replace('STATUS',str(status)).replace('OUTPUT',shlex.quote(output)))
        stub.chmod(0o700)

    def invoke(self, *args, data=''):
        return subprocess.run([self.binary,*args],env=self.env,input=data,text=True,capture_output=True,timeout=12)

    def test_pause(self):
        request = dict(jsonrpc='2.0',method='tools/call',params={'name':'acc_usage','arguments':{'language':'en'}})
        for signal in ({'num_turns':1}, {'total_cost_usd':0.1}, {'local_command':'other'},
                       {'num_turns':1,'result':{}}, {'total_cost_usd':0.1,'num_turns':'1'}):
            with self.subTest(signal=signal):
                self.log.write_text('')
                self.fixture('claude', json.dumps(signal))
                p = self.invoke('--mcp',data=''.join(json.dumps(dict(request,id=i))+'\n' for i in (1,2)))
                self.assertEqual(p.returncode,0,p.stderr)
                self.assertEqual(p.stdout.count('Model call detected'),2)
                self.assertEqual(self.log.read_text().count('-p /usage'),1)
                self.assertEqual(self.log.read_text().count('usage --json'),2)
                self.assertNotIn('auth status',self.log.read_text())

    def test_pause_with_trailing_json(self):
        # A later status line must not mask an earlier billable turn.
        self.fixture('claude', '{"num_turns":1}\n{"type":"status"}')
        request = dict(jsonrpc='2.0', method='tools/call', params={'name':'acc_usage','arguments':{'language':'en'}})
        payload = ''.join(json.dumps(dict(request, id=i))+'\n' for i in (1, 2))
        p = self.invoke('--mcp', data=payload)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.log.read_text().count('-p /usage'), 1)
        self.assertEqual(p.stdout.count('Model call detected'), 2)
        self.assertNotIn('auth status', self.log.read_text())

    def test_auth_fallback(self):
        self.assertIn('𝟿𝟽%',self.invoke('en').stdout)
        self.assertNotIn('auth status',self.log.read_text())
        self.fixture('claude','{"is_error":true,"result":"not logged in"}',1)
        self.assertIn('Sign in:',self.invoke('en').stdout)
        self.assertNotIn('auth status',self.log.read_text())
        self.fixture('claude','{"is_error":true,"result":"unspecified error"}',1)
        self.assertIn('Sign in:',self.invoke('en').stdout)
        self.assertEqual(self.log.read_text().count('auth status'),1)

    def test_cli(self):
        for args in [('oops',), ('--oops',), ('--layout',), ('en','zh'), ('--mcp','--layout','bad')]:
            p = self.invoke(*args)
            self.assertEqual((p.returncode, p.stdout), (2,''),args)
            self.assertIn('agent-quota',p.stderr)
        self.assertEqual(self.log.read_text(),'')
        self.assertIn('\u00a0', self.invoke('en').stdout)
        self.assertIn('剩余额度', self.invoke('zh','--layout','chat').stdout)
        self.assertIn('Remaining          Resets in', self.invoke('--layout','monospace').stdout)

    def test_adapter(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        import __init__ as adapter
        for preference, locale, expected in [('auto','zh_TW','zh'), ('en','zh_CN','en'),
                                             ('cmn-Hans','en','zh'), ('yue','en','zh'),
                                             ('und','zh','zh'), ('fr','zh','en')]:
            config = {'display':{'language':preference}}
            modules = {'hermes_cli.config':SimpleNamespace(load_config=lambda: config),
                       'hermes_constants':SimpleNamespace(get_hermes_home=lambda: self.folder)}
            with patch.dict(sys.modules,modules), patch.dict(os.environ,{'LC_ALL':'C','LANG':locale},clear=True), \
                 patch.object(adapter.subprocess,'run',side_effect=OSError()) as proc:
                error = adapter.quota()
                self.assertEqual('无法' in error, expected=='zh',preference)
                self.assertEqual(proc.call_args.kwargs['timeout'],150)
                def compile_or_run(args, **kwargs):
                    if args[0] == '/usr/bin/xcrun':
                        args[-1].touch()
                    return SimpleNamespace(stdout='fixture')
                proc.side_effect = compile_or_run
                self.assertEqual(adapter.quota(), 'fixture')
                binary, language = proc.call_args.args[0]
                binary.unlink()
                self.assertEqual(language, expected)

    def test_protocol_errors(self):
        invalid = {'jsonrpc':'2.0','method':'tools/call','params':{'name':'acc_usage'},'id':True}
        lines = ['{', '[]', '{}', json.dumps(invalid), '{"jsonrpc":"2.0","method":"notifications/initialized"}',
                 '{"jsonrpc":"2.0","method":"ping","id":"ok"}']
        p = self.invoke('--mcp', data='\n'.join(lines)+'\n')
        replies = [json.loads(line) for line in p.stdout.splitlines()]
        self.assertEqual([r['error']['code'] for r in replies[:-1]],[-32700,-32600,-32600,-32600])
        self.assertTrue(all(r['id'] is None for r in replies[:-1]))
        self.assertEqual(replies[-1]['id'],'ok')
        self.assertEqual(self.log.read_text(),'')

    def test_periods(self):
        buckets = [dict(id=w,window=w,remaining_fraction=n) for w,n in
                   [('daily',0.04),('14d',1),('45m',0.4),('weekly',0.8)]]
        self.fixture('agy', json.dumps({'command':{'data':{'groups':[{'name':'Gemini','buckets':buckets}]}}}))
        for lang in ('en','zh'):
            p = self.invoke(lang,'--layout','monospace')
            rows = [s for s in p.stdout.splitlines() if '% · ' in s]
            self.assertEqual({s.split()[0] for s in rows}, {'𝟻𝚑','𝟷𝚍','𝟷𝟺𝚍','𝟺𝟻𝚖','𝟽𝚍'})
            self.assertTrue(all(s.index('%') == 16 for s in rows))
            self.assertEqual(p.stdout.splitlines()[0], 'Remaining           Resets in' if lang=='en' else '剩余额度            距重置')

    @unittest.skipUnless(os.environ.get('AGENT_QUOTA_SDK_TEST') == '1', 'set AGENT_QUOTA_SDK_TEST=1 for mcp SDK')
    def test_sdk(self):
        self.fixture('agy', '{"command":{"data":{"groups":[{"name":"Gemini","buckets":[{"id":"a","window":"14d","remaining_fraction":0.4}]}]}}}')
        subprocess.run([sys.executable,'-B',ROOT/'test_mcp.py'], check=True, timeout=30,
                       env=dict(os.environ, AGENT_QUOTA_SERVER=str(self.binary)))
        self.assertEqual(self.log.read_text().count('-p /usage'),2)

    def test_swift(self):
        binary = self.folder/'unit-tests'
        sources = sorted((ROOT/'Core').glob('*.swift'))
        subprocess.run(['/usr/bin/xcrun','swiftc','-swift-version','6',*sources,
                        ROOT/'Format.swift',ROOT/'AgentQuotaTests.swift','-o',binary],check=True,timeout=180)
        subprocess.run([binary],check=True,timeout=30)


if __name__ == '__main__':
    unittest.main()
