"""Offline CLI/MCP integration. In fixture mode the program never searches for installed CLIs."""
import json
import os
import shlex
import select
from contextlib import contextmanager
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from build_support import VERSION

PYTHON = os.environ.get('AGENT_QUOTA_TEST_PYTHON', '/usr/bin/python3')
# Fixture mode is reachable only through this test launcher: CLIs come from the launcher's folder.
LAUNCHER = '''#!{python} -I -X utf8
import sys
sys.path.insert(0, {package!r})
from agent_quota.cli import main
sys.exit(main(sys.argv[1:], fixtures=True))
'''


def fixture_program(path, python=PYTHON):
    path.write_text(LAUNCHER.format(python=python, package=str(ROOT)))
    path.chmod(0o700)
    return path


@unittest.skipUnless(sys.platform == "darwin", "macOS runtime")
class RuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix='quota offline ')
        cls.addClassCleanup(temp.cleanup)
        cls.folder = Path(temp.name).resolve()
        cls.binary = fixture_program(cls.folder/'agent-quota')
        cls.env = dict(HOME=str(cls.folder), TMPDIR=str(cls.folder), PATH='/usr/bin:/bin', LANG='en_US.UTF-8')
        # Fail before the first query if this isn't the offline program.
        version = subprocess.check_output([cls.binary,'--version'],env=cls.env,text=True)
        if version.strip() != f'Agent Quota {VERSION} [offline]':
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

    @contextmanager
    def server(self):
        with subprocess.Popen([self.binary,'--mcp'],env=self.env,stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE,bufsize=0) as p:
            def send(method, request_id=None, **params):
                message = dict(jsonrpc='2.0',method=method,params=params)
                if request_id is not None:
                    message['id'] = request_id
                p.stdin.write((json.dumps(message)+'\n').encode())

            def receive(timeout=8):
                self.assertTrue(select.select([p.stdout],[],[],timeout)[0],'no MCP response')
                return json.loads(p.stdout.readline())

            try:
                yield send, receive
                p.stdin.close()
                self.assertEqual(p.wait(timeout=8), 0)
                self.assertEqual(p.stdout.read(), b'')
            finally:
                if p.poll() is None:
                    p.kill()

    def test_concurrent_calls(self):
        # Hold Claude until both control messages have been answered.
        gate = self.folder/'release'
        gate.unlink(missing_ok=True)
        stub = self.folder/'claude'
        stub.write_text(stub.read_text().replace('if [ "$1"', '''i=0
while [ ! -e release ] && [ "$i" -lt 120 ]; do
    sleep 0.05
    i=$((i+1))
done
if [ "$1"'''))
        with self.server() as (send, receive):
            send('tools/call',1,name='acc_usage',arguments={'language':'en','layout':'monospace'})
            send('tools/call','1',name='acc_usage',arguments={'language':'zh','layout':'chat'})
            send('tools/call',3,name='acc_usage')
            send('notifications/cancelled',requestId=3)
            # Canonically equivalent strings are distinct JSON-RPC IDs, including for cancellation.
            for request_id in ('é', 'e\u0301', 'cancel-é', 'cancel-e\u0301'):
                send('tools/call',request_id,name='acc_usage')
            send('notifications/cancelled',requestId='cancel-e\u0301')
            send('ping',4)
            send('tools/list',5)
            try:
                self.assertEqual(receive(3)['id'],4)
                self.assertEqual(receive(3)['result']['tools'][0]['name'],'acc_usage')
            finally:
                gate.touch()
            replies = [receive() for _ in range(5)]
            self.assertCountEqual([r['id'] for r in replies], [1, '1', 'é', 'e\u0301', 'cancel-é'])
            reports = {r['id']:r['result']['content'][0]['text'] for r in replies}
            self.assertIn('Remaining          Resets in',reports[1])
            self.assertIn('剩余额度\u00a0',reports['1'])
            self.assertEqual(self.log.read_text().count('-p /usage'),1)
            self.assertEqual(self.log.read_text().count('usage --json'),1)

    def test_cancel_keeps_pause(self):
        self.fixture('claude','{"num_turns":1}')
        with self.server() as (send,receive):
            send('tools/call',1,name='acc_usage')
            send('notifications/cancelled',requestId=1)
            send('tools/call',2,name='acc_usage',arguments={'language':'en'})
            first = receive()
            self.assertEqual(first['id'],2)
            self.assertIn('Model call detected',str(first))
            send('tools/call',3,name='acc_usage',arguments={'language':'en'})
            self.assertIn('Model call detected',str(receive()))
        self.assertEqual(self.log.read_text().count('-p /usage'),1)

    def test_pause(self):
        request = dict(jsonrpc='2.0',method='tools/call',params={'name':'acc_usage','arguments':{'language':'en'}})
        for signal in ({'num_turns':1}, {'total_cost_usd':0.1}, {'local_command':'other'},
                       {'num_turns':1,'result':{}}, {'total_cost_usd':0.1,'num_turns':'1'}):
            with self.subTest(signal=signal):
                self.log.write_text('')
                self.fixture('claude', json.dumps(signal))
                with self.server() as (send,receive):
                    for i in (1,2):
                        send(request['method'],i,**request['params'])
                        reply = receive()
                        self.assertEqual(reply['id'],i)
                        self.assertIn('Model call detected',reply['result']['content'][0]['text'])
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

    def test_safe_errors(self):
        self.fixture('claude',json.dumps({'is_error':True,'result':'connection refused: private-123'}),1)
        self.fixture('agy','{"status":"error","message":"unexpected private-123"}',17)
        for lang, network, failure in [('zh','网络不可用','查询失败'),('en','Network unavailable','Query failed')]:
            p = self.invoke(lang)
            self.assertIn('Claude Code\n'+network+'\n',p.stdout)
            self.assertIn('Antigravity (Gemini)\n'+failure+'\n',p.stdout)
            self.assertNotIn('private-123',p.stdout+p.stderr)
        self.fixture('agy','not logged in',1)
        self.assertIn('agy login',self.invoke('en').stdout)
        # An error status in `message` with exit 0 is classified too.
        self.fixture('agy','{"status":"error","message":"not logged in"}',0)
        self.assertIn('agy login',self.invoke('en').stdout)

    def test_billing_requires_affirmative_status(self):
        for line, active in [("Not using your overages", False),
                             ("You're not using your overages", False),
                             ("Using your overages is disabled", False),
                             ("What's contributing to your usage\nUsing your overages", False),
                             ("  You're using your overages.  \nWhat's contributing to your usage", True)]:
            with self.subTest(line=line):
                self.fixture('claude', json.dumps({'num_turns':0, 'local_command':'usage',
                                                   'result':'Current session: 3% used\n' + line}))
                out = self.invoke('en').stdout
                self.assertIn('𝟿𝟽%', out)
                self.assertEqual('Extra usage billing is active' in out, active)

    def test_billing_and_unused_metadata(self):
        self.fixture('claude', json.dumps({'num_turns':0,'local_command':'usage',
                                           'result':'Current session: 3% used\nUsing your overages'}))
        self.fixture('agy',json.dumps({'tier':{},'command':{'data':{'groups':[{'name':'Gemini','buckets':[
            {'id':'a','window':'daily','remaining_fraction':0.7}]}]}}}))
        for lang, expected in [('en','Extra usage billing is active'),('zh','正在使用超额按量计费')]:
            out = self.invoke(lang).stdout
            self.assertIn('Claude Code\n⚠ '+expected+'\n𝟻𝚑',out)
            self.assertIn('𝟽𝟶%',out)
        self.assertNotIn('auth status',self.log.read_text())

    def test_codex(self):
        stub = self.folder/'codex'
        stub.write_text("""#!/bin/sh
cd "$(dirname "$0")" || exit 1
IFS= read -r first || exit 2
printf '%s\\n' "$first" > handshake
printf '%s\\n' '{"jsonrpc":"2.0","id":1,"result":{}}'
IFS= read -r ready || exit 2
IFS= read -r request || exit 2
printf '%s\\n%s\\n' "$ready" "$request" >> handshake
printf '%s\\n' '{"jsonrpc":"2.0","id":2,"result":{"rateLimits":{"primary":{"usedPercent":23,"windowDurationMins":300},"secondary":{"usedPercent":70,"windowDurationMins":10080}}}}'
""")
        self.addCleanup(stub.unlink)
        stub.chmod(0o700)
        p = self.invoke('en', '--layout', 'monospace')
        self.assertEqual(p.returncode, 0, p.stderr)
        first, ready, request = map(json.loads, (self.folder/'handshake').read_text().splitlines())
        self.assertEqual(first['params']['clientInfo'], {'name':'agent-quota', 'version':VERSION})
        self.assertEqual((first['method'],ready['method'],request['method']),
                         ('initialize','initialized','account/rateLimits/read'))
        section = p.stdout.split('Codex\n')[1].split('\n\n')[0]
        self.assertIn('𝟽𝟽%',section)
        self.assertIn('𝟹𝟶%',section)

    def test_cli(self):
        for args in [('oops',), ('--oops',), ('--layout',), ('en','zh'), ('--mcp','--layout','bad'),
                     ('--layout','chat','--layout','chat'), ('--layout','chat','--version')]:
            p = self.invoke(*args)
            self.assertEqual((p.returncode, p.stdout), (2,''),args)
            self.assertIn('agent-quota',p.stderr)
        self.assertEqual(self.log.read_text(),'')
        self.assertIn('Remaining\u00a0\u00a0\u2800', self.invoke('en').stdout)
        self.assertIn('剩余额度', self.invoke('zh','--layout','chat').stdout)
        self.assertIn('Remaining          Resets in', self.invoke('--layout','monospace').stdout)
        # --layout may come first, as with the Claude Code /acc options.
        self.assertIn('Remaining          Resets in', self.invoke('--layout','monospace','en').stdout)
        # Legacy Hermes quick commands pass display.language, which may be empty, auto or a BCP-47 tag.
        self.assertIn('剩余额度', self.invoke('zh-CN').stdout)
        for legacy in ('', 'auto', 'pt-BR'):
            p = self.invoke(legacy)
            self.assertEqual(p.returncode, 0, (legacy, p.stderr))
            self.assertIn('Codex', p.stdout, legacy)

    def test_isolated_config(self):
        paths = {name:self.folder/name for name in ['CLAUDE_CONFIG_DIR','CODEX_HOME']}
        for path in paths.values():
            path.mkdir(mode=0o700)
        self.env = dict(self.env, **{k:str(v) for k,v in paths.items()}, ANTHROPIC_API_KEY='fake')
        for name in ['claude','agy','codex']:
            stub = self.folder/name
            if name == 'codex':
                self.addCleanup(stub.unlink)
            stub.write_text('#!/bin/sh\ncd "$(dirname "$0")" || exit 1\n'
                            'printf "%s|%s|%s" "$CLAUDE_CONFIG_DIR" "$CODEX_HOME" "$ANTHROPIC_API_KEY" > '+name+'.vars\n')
            stub.chmod(0o700)
        self.invoke('en')
        for name, key in [('claude', 'CLAUDE_CONFIG_DIR'), ('codex', 'CODEX_HOME'), ('agy', None)]:
            # Foundation may spell /private/var/... as /var/... on macOS.
            values = (self.folder/(name+'.vars')).read_text().split('|')
            self.assertEqual(len(values), 3)
            for field, value in zip(('CLAUDE_CONFIG_DIR', 'CODEX_HOME', 'ANTHROPIC_API_KEY'), values):
                if field == key:
                    self.assertTrue(os.path.isabs(value) and os.path.samefile(value, paths[key]), name)
                else:
                    self.assertEqual(value, '', (name, field))
        for path in paths.values():
            path.chmod(0o777)
        (self.folder/'claude.vars').unlink()
        self.env['CODEX_HOME'] = '../relative'
        (self.folder/'codex.vars').unlink()
        out = self.invoke('en').stdout
        # Each provider names the override to fix: a shared folder for Claude, a relative path for Codex.
        self.assertIn('Claude Code\nInvalid or unsafe CLAUDE_CONFIG_DIR', out)
        self.assertIn('Codex\nInvalid or unsafe CODEX_HOME', out)
        self.assertFalse((self.folder/'claude.vars').exists())
        self.assertFalse((self.folder/'codex.vars').exists())

    def test_tool_input_errors(self):
        with self.server() as (send, receive):
            send('initialize', 1, protocolVersion='2025-11-25')
            self.assertEqual(receive()['result']['protocolVersion'], '2025-11-25')
            send('notifications/initialized')
            for i, params in enumerate(({}, {'name':'unknown'}, {'name':'acc_usage','arguments':[]}), 2):
                send('tools/call', i, **params)
                self.assertEqual(receive()['error']['code'], -32602)
            for i, args in enumerate(({'language':'fr'}, {'layout':'wide'}, {'language':None},
                                      {'layout':False}, {'unexpected':'private'}), 5):
                send('tools/call', i, name='acc_usage', arguments=args)
                reply = receive()
                self.assertEqual(reply['id'], i)
                self.assertNotIn('error', reply)
                self.assertIs(reply['result']['isError'], True)
                text = reply['result']['content'][0]['text']
                self.assertIn('language', text)
                self.assertIn('layout', text)
                self.assertNotIn('private', text)
        self.assertEqual(self.log.read_text(), '')

    def test_protocol_errors(self):
        invalid = {'jsonrpc':'2.0','method':'tools/call','params':{'name':'acc_usage'},'id':True}
        lines = ['', '  ', '{', '[]', '{}', json.dumps(invalid), '{"jsonrpc":"2.0","method":"notifications/initialized"}',
                 '{"jsonrpc":"2.0","method":"ping","params":null,"id":"null-params"}',
                 '{"jsonrpc":"2.0","method":"ping","id":"ok"}']
        p = self.invoke('--mcp', data='\n'.join(lines)+'\n')
        replies = [json.loads(line) for line in p.stdout.splitlines()]
        self.assertEqual([r['error']['code'] for r in replies[:-2]],[-32700,-32600,-32600,-32600])
        self.assertTrue(all(r['id'] is None for r in replies[:-2]))
        self.assertEqual([r['id'] for r in replies[-2:]],['null-params','ok'])
        self.assertEqual(replies[-2]['result'],{})
        self.assertEqual(self.log.read_text(),'')

    def test_gemini_groups(self):
        pro = {'name':'Gemini Pro', 'buckets':[dict(id='a', window='daily', remaining_fraction=0.33)]}
        flash = {'name':'Gemini Flash', 'buckets':[dict(id='b', window='daily', remaining_fraction=0.77)]}
        other = dict(pro, name='Claude / Gemini')
        for first, second in ((pro, flash), (flash, pro)):
            self.fixture('agy', json.dumps({'command':{'data':{'groups':[other, first, second]}}}))
            report = self.invoke('en').stdout.split('Antigravity (Gemini)')[-1]
            self.assertNotIn('Claude', report)
            self.assertEqual(report.count('% · '), 2)
            self.assertLess(report.index(first['name']), report.index(second['name']))
            self.assertRegex(report, 'Gemini Pro\n[^\n]*𝟹𝟹%')
            self.assertRegex(report, 'Gemini Flash\n[^\n]*𝟽𝟽%')
        self.fixture('agy', json.dumps({'command':{'data':{'groups':[other, pro]}}}))
        single = self.invoke('zh').stdout
        self.assertIn('𝟹𝟹%', single)
        self.assertNotIn('Gemini Pro', single)

        groups = [dict(pro, buckets=[])] + [dict(pro, name=f'Gemini {n:02}') for n in range(17)]
        self.fixture('agy', json.dumps({'command':{'data':{'groups':groups}}}))
        report = self.invoke('en').stdout.split('Antigravity (Gemini)')[-1]
        self.assertEqual(report.count('% · '), 16)
        self.assertIn('Gemini 15', report)
        self.assertNotIn('Gemini 16', report)

    def test_weekly_scope_is_not_a_period(self):
        self.fixture('claude', json.dumps(dict(num_turns=0, local_command='usage',
                                              result='Current week (5小时): 33% used')))
        for lang in ('zh', 'en'):
            self.assertIn('5小时\n𝟽𝚍 ', self.invoke(lang).stdout)

    def test_gemini_group_captions(self):
        long = 'Gemini ' + 'x'*30
        names = ['Gemini\n\x1b[31mPro\x1b[0m', 'Gemini Pro', long+'A', long+'B']
        groups = [dict(name=name, buckets=[dict(id='a', window='daily', remaining_fraction=0.5)])
                  for name in names]
        self.fixture('agy', json.dumps({'command':{'data':{'groups':groups}}}))
        report = self.invoke('en').stdout.split('Antigravity (Gemini)')[-1]
        self.assertNotIn('\x1b', report)
        self.assertEqual(report.count('% · '), 4)
        labels = [line for line in report.splitlines() if line.startswith('Gemini')]
        self.assertEqual(labels, ['Gemini Pro (1)', 'Gemini Pro (2)', long[:20]+' (1)', long[:20]+' (2)'])

    def test_gemini_label_cannot_set_period(self):
        # A display name is not a duration, even if it matches a legacy label.
        buckets = [dict(id='a', name='每周', remaining_fraction=0.6)]
        self.fixture('agy', json.dumps({'command':{'data':{'groups':[{'name':'Gemini','buckets':buckets}]}}}))
        report = self.invoke('zh').stdout.split('Antigravity (Gemini)')[-1]
        self.assertIn('每周\n?? ', report)
        self.assertNotIn('𝟽𝚍', report)

    def test_gemini_padded_periods(self):
        buckets = [dict(id=w, window=w, remaining_fraction=0.5)
                   for w in (' 14d ', '\tWEEKLY ', ' Daily\n', ' 5h ')]
        self.fixture('agy', json.dumps({'command':{'data':{'groups':[{'name':'Gemini','buckets':buckets}]}}}))
        section = self.invoke('en').stdout.split('Antigravity (Gemini)')[-1]
        lines = [line for line in section.splitlines() if '% · ' in line]
        # Chat output pads shorter periods with braille blanks, which are not whitespace.
        self.assertEqual([line.replace('\u2800', ' ').split()[0] for line in lines], ['𝟻𝚑', '𝟷𝚍', '𝟽𝚍', '𝟷𝟺𝚍'])
        self.assertEqual({line.index('⣿') for line in lines}, {4}, lines)

    def test_fixtures_never_fall_back_to_path(self):
        decoys = self.folder/'decoys'
        decoys.mkdir()
        self.env = dict(self.env, PATH=str(decoys)+':/usr/bin:/bin')
        names = ('claude', 'codex', 'agy')
        marker = decoys/'called'
        for name in names:
            decoy = decoys/name
            decoy.write_text('#!/bin/sh\ntouch '+shlex.quote(str(marker))+'\nexit 1\n')
            decoy.chmod(0o700)
            sibling = self.folder/name
            sibling.unlink(missing_ok=True)
            self.addCleanup(sibling.unlink, missing_ok=True)
        for state in ('missing', 'not executable'):
            with self.subTest(state=state):
                if state == 'not executable':
                    for name in names:
                        (self.folder/name).touch(mode=0o600)
                report = self.invoke('en')
                self.assertEqual(report.returncode, 0, report.stderr)
                for name in names:
                    self.assertIn('Not found: '+name, report.stdout)
                self.assertFalse(marker.exists())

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
        from importlib.util import find_spec
        if find_spec('mcp') is None:
            self.fail('AGENT_QUOTA_SDK_TEST=1 requires Python 3.10+ with the mcp SDK. '
                      'Omit this flag to run the offline suite without the SDK.')
        self.fixture('agy', '{"command":{"data":{"groups":[{"name":"Gemini","buckets":[{"id":"a","window":"14d","remaining_fraction":0.4}]}]}}}')
        subprocess.run([sys.executable,'-B',ROOT/'Tests'/'test_mcp.py'], check=True, timeout=30,
                       env=dict(os.environ, AGENT_QUOTA_SERVER=str(self.binary)))
        self.assertEqual(self.log.read_text().count('-p /usage'),2)



class ProcessTests(unittest.TestCase):
    """run_one_shot: the timeout covers the whole run, including a child that outlives its output."""

    def run_script(self, script, timeout):
        sys.path.insert(0, str(ROOT))
        from agent_quota import process
        start = time.monotonic()
        try:
            result = process.run_one_shot('/bin/sh', ['-c', script], {'PATH': '/usr/bin:/bin'}, timeout)
        except process.ProcessRunnerError as error:
            return error.reason, time.monotonic() - start
        return result, time.monotonic() - start

    def test_child_that_closes_its_output_still_times_out(self):
        for script in ('echo hi; exec >&- 2>&-; sleep 30', "exec >&- 2>&-; trap '' TERM; sleep 30"):
            with self.subTest(script=script):
                outcome, elapsed = self.run_script(script, 1.0)
                self.assertEqual(outcome, 'timeout')
                self.assertLess(elapsed, 5)

    def test_child_that_exits_after_closing_its_output(self):
        result, elapsed = self.run_script('echo hi; exec >&- 2>&-; sleep 0.3', 5.0)
        self.assertEqual((result.exit_code, result.stdout), (0, b'hi\n'))
        self.assertLess(elapsed, 4)


if __name__ == '__main__':
    unittest.main()
