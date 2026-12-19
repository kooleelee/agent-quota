"""Swift ↔ Python parity for the port on branch rewrite/python (py/README.md).

The same offline fixtures go to the Swift fixtures build and to the Python port. Reports must be
byte-identical, and the fake codex must see the same arguments, folder, environment and requests.
Only ported providers are compared; Claude Code and Antigravity stay missing in both.

A cold Swift module cache makes the first build take 2–3 minutes. Set AGENT_QUOTA_SWIFT_CACHE to a
private folder kept between runs (created with mode 700) to reuse it; CI builds from scratch.
"""
import difflib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parent.parent
PY = ROOT/'py'
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(PY))
import build_support  # noqa: E402
from build_support import VERSION, compile_swift, module_cache  # noqa: E402

PYTHON = os.environ.get('AGENT_QUOTA_PARITY_PYTHON', sys.executable)

LAUNCHER = '''#!{python} -I -X utf8
import sys
sys.path.insert(0, {package!r})
from agent_quota.cli import main
sys.exit(main(sys.argv[1:], fixtures=True))
'''

# The environment is recorded by sh before any interpreter can add variables of its own.
CODEX_STUB = '''#!/bin/sh
here=$(dirname "$0")
/usr/bin/env > "$here/codex.env"
pwd > "$here/codex.cwd"
printf '%s\\n' "$0" "$@" > "$here/codex.argv"
exec {python} -I -X utf8 "$here/codex_steps.py"
'''

STEPS = r'''import json, os, sys, time
here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, 'scenario.json')) as f:
    steps = json.load(f)
received = []
def save():
    # Atomic: the client may stop this process at any moment once it has what it needs.
    with open(os.path.join(here, 'codex.stdin.tmp'), 'w') as f:
        json.dump(received, f)
    os.replace(os.path.join(here, 'codex.stdin.tmp'), os.path.join(here, 'codex.stdin'))
def write(fd, data):
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view):]
for op, arg in steps:
    if op == 'read':
        line = sys.stdin.buffer.readline()
        received.append(line.decode('utf-8', 'replace'))
        save()
        if not line:
            break
    elif op == 'out':
        write(1, arg.encode('utf-8', 'surrogatepass'))
    elif op == 'repeat':
        write(1, (arg[0] * arg[1]).encode('utf-8'))
    elif op == 'err':
        write(2, arg.encode('utf-8', 'surrogatepass'))
    elif op == 'sleep':
        time.sleep(arg)
    elif op == 'exit':
        save()
        os._exit(arg)
save()
'''

INIT_OK = '{"jsonrpc":"2.0","id":1,"result":{}}\n'


def handshake(*lines):
    """A codex that answers initialize, waits for both follow-up messages and prints `lines`."""
    return [['read', None], ['out', INIT_OK], ['read', None], ['read', None]] + [['out', line] for line in lines]


def response(result):
    return json.dumps({'jsonrpc': '2.0', 'id': 2, 'result': result}, ensure_ascii=False) + '\n'


def limits(primary=None, secondary=None, **extra):
    snapshot = dict(extra)
    if primary is not None:
        snapshot['primary'] = primary
    if secondary is not None:
        snapshot['secondary'] = secondary
    return snapshot


def window(used, minutes=None, resets=None):
    value = {'usedPercent': used}
    if minutes is not None:
        value['windowDurationMins'] = minutes
    if resets is not None:
        value['resetsAt'] = resets
    return value


@unittest.skipUnless(sys.platform == 'darwin', 'macOS Swift runtime')
class ParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix='quota parity ')
        cls.addClassCleanup(temp.cleanup)
        cls.folder = Path(temp.name).resolve()
        cache = os.environ.get('AGENT_QUOTA_SWIFT_CACHE')
        cls.cache = Path(cache).resolve() if cache else cls.folder
        cls.cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        cls.swift = cls.folder/'agent-quota'
        compile_swift(cls.swift, cls.cache, mode='fixtures')
        cls.python = cls.folder/'agent-quota-python'
        cls.python.write_text(LAUNCHER.format(python=PYTHON, package=str(PY)))
        cls.python.chmod(0o700)
        (cls.folder/'codex_steps.py').write_text(STEPS)
        cls.env = dict(HOME=str(cls.folder), TMPDIR=str(cls.folder), PATH='/usr/bin:/bin', LANG='en_US.UTF-8')
        for binary, suffix in ((cls.swift, ' [offline]'), (cls.python, ' [offline]')):
            version = subprocess.run([binary, '--version'], env=cls.env, capture_output=True, text=True, timeout=30)
            if version.stdout != f'Agent Quota {VERSION}{suffix}\n':
                raise RuntimeError(f'Expected an offline build: {binary}: {version.stdout!r} {version.stderr!r}')

    def setUp(self):
        self.remove_codex()

    def remove_codex(self):
        for name in ('codex', 'scenario.json', 'codex.env', 'codex.cwd', 'codex.argv', 'codex.stdin'):
            (self.folder/name).unlink(missing_ok=True)

    def codex(self, steps, mode=0o700):
        stub = self.folder/'codex'
        stub.write_text(CODEX_STUB.format(python=shlex.quote(PYTHON)))
        stub.chmod(mode)
        (self.folder/'scenario.json').write_text(json.dumps(steps))

    def run_one(self, binary, args, env):
        for name in ('codex.env', 'codex.cwd', 'codex.argv', 'codex.stdin'):
            (self.folder/name).unlink(missing_ok=True)
        p = subprocess.run([str(binary), *args], env=env, capture_output=True, timeout=90)
        seen = {}
        for name in ('codex.env', 'codex.cwd', 'codex.argv'):
            path = self.folder/name
            seen[name] = path.read_text() if path.exists() else None
        stdin = self.folder/'codex.stdin'
        # Swift's JSONEncoder orders keys at random: compare requests as JSON, and the framing.
        seen['requests'] = ([(json.loads(line) if line.strip() else None, line.endswith('\n'))
                             for line in json.loads(stdin.read_text())] if stdin.exists() else None)
        return p.returncode, p.stdout, p.stderr, seen

    def same(self, *args, env=None, label=None):
        """Runs both builds with `args`; returns the shared stdout text."""
        env = self.env if env is None else env
        swift = self.run_one(self.swift, args, env)
        python = self.run_one(self.python, args, env)
        name = label or ' '.join(args) or '(no arguments)'
        for part, a, b in zip(('status', 'stdout', 'stderr'), swift[:3], python[:3]):
            if a != b:
                diff = '\n'.join(difflib.unified_diff(
                    a.decode('utf-8', 'replace').splitlines() if isinstance(a, bytes) else [repr(a)],
                    b.decode('utf-8', 'replace').splitlines() if isinstance(b, bytes) else [repr(b)],
                    'swift', 'python', lineterm=''))
                self.fail(f'{name}: {part} differs\n{diff}\nswift  {a!r}\npython {b!r}')
        self.assertEqual(python[3], swift[3], f'{name}: what codex saw differs')
        return swift[1].decode('utf-8')

    def same_layouts(self, label, env=None):
        reports = []
        for args in (('en', '--layout', 'monospace'), ('zh', '--layout', 'chat'), ('en', '--layout', 'chat'),
                     ('zh', '--layout', 'monospace')):
            reports.append(self.same(*args, env=env, label=f'{label}: {" ".join(args)}'))
        return reports[0]

    def scenario(self, label, steps, layouts=False, env=None):
        self.codex(steps)
        report = self.same_layouts(label, env) if layouts else self.same('en', '--layout', 'monospace',
                                                                          env=env, label=label)
        self.assertNotIn('Not found: codex', report, label)
        return report

    # Arguments and language

    def test_arguments(self):
        cases = [(), ('en',), ('zh',), ('zh-CN',), ('pt-BR',), ('',), ('auto',), ('AUTO',), ('zh_TW',), ('und',),
                 ('EN',), ('--help',), ('-h',), ('--version',), ('oops',), ('--oops',), ('--layout',), ('en', 'zh'),
                 ('--layout', 'chat', '--layout', 'chat'), ('--layout', 'chat', '--version'), ('--layout', 'bad'),
                 ('--layout', 'monospace', 'en'), ('en', '--layout', 'chat'), ('--layout', 'chat', '--help'),
                 ('-h', '--layout', 'monospace'), ('zh-Hans-CN',), ('x',), ('toolong',), ('e1',), ('en-',),
                 ('en-123456789',), ('en\n',), ('zh\u00a0',), ('ｚｈ',), ('--layout', '--layout'), ('--Version',)]
        for args in cases:
            with self.subTest(args=args):
                self.same(*args)

    def test_language_from_environment(self):
        base = dict(self.env)
        del base['LANG']
        cases = [{}, {'LANG': 'zh_CN.UTF-8'}, {'LANG': 'C'}, {'LANG': 'C.UTF-8'}, {'LANG': 'POSIX'},
                 {'LC_ALL': 'zh_TW.UTF-8', 'LANG': 'en_US.UTF-8'}, {'LC_MESSAGES': 'zh'}, {'LANGUAGE': 'zh:en'},
                 {'LANGUAGE': 'und', 'LANG': 'zh_CN'}, {'LANG': ' zh '}, {'LANG': 'yue-HK'}, {'LANG': 'cmn'},
                 {'LANG': 'zho'}, {'LC_ALL': '', 'LANG': 'zh'}, {'LANG': '\u212ao'}, {'LANG': 'ZH-hk'},
                 # Locales without a codeset stop Python 3.9 at startup unless it runs with -X utf8.
                 {'LANG': 'en_US'}, {'LANG': 'de_DE', 'LC_CTYPE': 'ja_JP'}, {'LC_ALL': 'zh_TW'}]
        for extra in cases:
            with self.subTest(env=extra):
                self.same(env=dict(base, **extra), label=f'language {extra}')

    # Codex reports

    def test_codex_formats(self):
        # Reset times are relative to each scenario's start; both builds run within seconds, and
        # the 30-second margins keep them in the same minute.
        def later(seconds):
            return time.time() + seconds

        self.scenario('basic', handshake(response({'rateLimits': limits(window(23, 300), window(70, 10080))})),
                      layouts=True)
        self.scenario('full', handshake(response({'rateLimits': limits(window(0, 300), window(0, 10080))})),
                      layouts=True)
        self.scenario('resets', handshake(response({'rateLimits': limits(
            window(10, 300, later(3 * 3600 + 30)), window(55.5, 10080, later(2 * 86400 + 5 * 3600 + 30)))})),
            layouts=True)
        self.scenario('resets 2', handshake(response({'rateLimits': limits(
            window(99.5, 300, later(45 * 60 + 30)), window(28.5, 10080, later(5 * 86400 + 30)))})), layouts=True)
        for label, resets in (('past', lambda: later(-100)), ('zero', lambda: 0), ('placeholder', lambda: 86400),
                              ('just valid', lambda: 86400.5), ('2100', lambda: 4102444800),
                              ('before 2100', lambda: 4102444799), ('negative', lambda: -5), ('far', lambda: 1e10),
                              ('20 s', lambda: later(20)), ('1 h', lambda: later(3630))):
            self.scenario(f'reset {label}', handshake(response({'rateLimits': limits(
                window(0, 300, resets()), window(30, 10080, resets()))})))
        for used in (71.5, 0.5, 99.5, 99.6, 100, 150, -20, 1e-9, 99.99999, 0.4999999999999999, 50):
            self.scenario(f'used {used}', handshake(response({'rateLimits': limits(window(used))})))

    def test_codex_periods(self):
        minutes = [60, 90, 4320, 299, 10001, 0, -5, None, 45, 120, 1440, 1441, 525600, 100000, 1]
        groups = {f'g{index:02d}': limits(window(10, value), window(20, value), limitName=f'G{index}')
                  for index, value in enumerate(minutes)}
        self.scenario('periods', handshake(response({'rateLimitsByLimitId': groups})), layouts=True)
        for value in minutes:
            self.scenario(f'period {value}', handshake(response({'rateLimits': limits(window(5, value))})))

    def test_codex_groups(self):
        names = [None, '  Spaced  ', '', '\u001b[31mRed\u001b[0m', 'Bidi\u202eTest\u2066x', 'Very long name that exceeds '
                 'twenty-four characters', '名字很长的限额组名称超过二十四个字符的情况测试一下好吗',
                 '\U0001F468\u200d\U0001F469\u200d\U0001F467 family',
                 '   ', 'tab\tand\nnewline', 'e\u0301 combining', '\u0600 prepend', 'zwj\u200d', 'x\u0007bell',
                 '\u2028line', 'ok']
        keys = ['codex', 'other_b', 'other_a', '\u00e9', 'e\u0301x', 'Z', 'a', 'B', 'codex_other', '0', '\u00fc',
                'k\u0308', '\u3131', '\U0001F642', 'longkey' * 5, 'z z']
        groups = {key: limits(window(index * 6, 300), limitName=name)
                  for index, (key, name) in enumerate(zip(keys, names))}
        self.scenario('groups', handshake(response({'rateLimitsByLimitId': groups})), layouts=True)
        duplicates = {f'k{index}': limits(window(index), limitName=name) for index, name in enumerate(
            ['Same', 'Same', 'Same (1)', 'A' * 30, 'A' * 31, 'A' * 24 + ' B', 'Same', '  Same', '\u00e9', 'e\u0301'])}
        self.scenario('duplicate titles', handshake(response({'rateLimitsByLimitId': duplicates})), layouts=True)
        many = {f'limit{index:02d}': limits(window(index), limitName=f'L{index}') for index in range(20)}
        many.update({f'empty{index}': limits() for index in range(5)})
        self.scenario('many groups', handshake(response({'rateLimitsByLimitId': many})))
        self.scenario('empty map', handshake(response({'rateLimitsByLimitId': {},
                                                       'rateLimits': limits(window(5), limitId='x')})))
        self.scenario('limit id', handshake(response({'rateLimits': limits(window(5), window(6), limitId='other',
                                                                          limitName='Pro')})))
        self.scenario('limit id only', handshake(response({'rateLimits': limits(window(5), limitId='other')})))

    def test_codex_json(self):
        good = '"rateLimits":{"primary":{"usedPercent":10,"windowDurationMins":300}}'
        lines = {
            'float ids': ['{"jsonrpc":"2.0","id":1.0,"result":{}}\n', None,
                          '{"jsonrpc":"2.0","id":2e0,"result":{%s}}\n' % good],
            'duplicate keys': ['{"id":1,"id":2,"result":{}}\n', None,
                               '{"id":2,"result":{%s},"result":null}\n' % good],
            'trailing commas': [INIT_OK, None, '{"id":2,"result":{"rateLimits":{"primary":{"usedPercent":10,},},},}\n'],
            'unused garbage': [INIT_OK, None, '{"id":2,"x":"\\q","y":01,"z":-,"w":"\\ud800","result":{%s}}\n' % good],
            'notifications first': [INIT_OK, None, '{"method":"note","params":{}}\nhello\n[]\n{}\n\n{"id":3,"error":{}}\n'
                                    '{"id":"2","result":{}}\n{"id":2,"result":{%s}}\n' % good],
            'CRLF': [INIT_OK.replace('\n', '\r\n'), None, '{"id":2,"result":{%s}}\r\n' % good],
            'no final newline': [INIT_OK, None, '{"id":2,"result":{%s}}' % good],
            'BOM': [INIT_OK, None, '\ufeff{"id":2,"result":{%s}}\n' % good],
            'deep unused 500': [INIT_OK, None, '{"id":2,"d":%s,"result":{%s}}\n' % ('[' * 500 + ']' * 500, good)],
            'deep unused 520': [INIT_OK, None, '{"id":2,"d":%s,"result":{%s}}\n' % ('[' * 520 + ']' * 520, good)],
            'NaN': [INIT_OK, None, '{"id":2,"result":{"rateLimits":{"primary":{"usedPercent":NaN}}}}\n'],
        }
        for label, (first, _, second) in lines.items():
            steps = [['read', None], ['out', first], ['read', None], ['read', None], ['out', second],
                     ['err', 'some failure\n']]
            self.scenario(label, steps)
        bad_results = ['{"rateLimits":{"primary":{"usedPercent":"23"}}}', '{"rateLimits":{"primary":{"usedPercent":true}}}',
                       '{"rateLimits":{"primary":{"usedPercent":null}}}', '{"rateLimits":{"primary":{"usedPercent":1e400}}}',
                       '{"rateLimits":{"primary":{"usedPercent":1e-400}}}', '{"rateLimits":{"primary":{}}}',
                       '{"rateLimits":{"primary":{"usedPercent":5,"windowDurationMins":1.5}}}',
                       '{"rateLimits":{"primary":{"usedPercent":5,"windowDurationMins":9223372036854775808}}}',
                       '{"rateLimits":{"primary":{"usedPercent":5,"windowDurationMins":3e2}}}',
                       '{"rateLimits":{"primary":{"usedPercent":5,"resetsAt":"soon"}}}',
                       '{"rateLimits":{"limitName":"\\ud800","primary":{"usedPercent":5}}}',
                       '{"rateLimits":{"limitName":5,"primary":{"usedPercent":5}}}', 'null', '[]', '{}', '"x"',
                       '{"rateLimits":null}', '{"rateLimits":{}}', '{"rateLimits":[]}',
                       '{"rateLimitsByLimitId":{"a":null}}', '{"rateLimitsByLimitId":[]}',
                       '{"rateLimitsByLimitId":{"a":{}},"rateLimits":{"primary":{"usedPercent":5}}}',
                       '{"rateLimits":{"primary":{"usedPercent":5}},"rateLimitsByLimitId":{"a":{"primary":5}}}',
                       '{"rateLimits":{"primary":{"usedPercent":-0}}}', '{"rateLimits":{"primary":{"usedPercent":1E1}}}',
                       '{"rateLimits":{"primary":{"usedPercent":5.0000000000000001,"resetsAt":1e300}}}']
        for result in bad_results:
            self.scenario(f'result {result}', [['read', None], ['out', INIT_OK], ['read', None], ['read', None],
                                               ['out', '{"jsonrpc":"2.0","id":2,"result":%s}\n' % result]])

    def test_codex_errors(self):
        errors = ['{"code":-32000,"message":"Unauthorized"}', '{"code":-32601}', '{"code":"E1"}', '{"code":1.5}',
                  '{"code":1,"message":null}', '{"message":""}', '{"message":"error sending request for url"}',
                  '{"message":"request timeout"}', '{"message":"HTTP/1.1 401"}', '{"message":"atlas"}',
                  '{"message":"TLS handshake failed"}', '{"message":"proxy authentication required (HTTP 407)"}',
                  '{"message":"account authentication required"}', '{"message":5}', '"bad"', 'null', '{}']
        for error in errors:
            for request_id in (1, 2):
                line = '{"jsonrpc":"2.0","id":%d,"error":%s}\n' % (request_id, error)
                steps = ([['read', None], ['out', line]] if request_id == 1 else handshake(line))
                self.scenario(f'error {request_id} {error}', steps + [['err', 'Error: not logged in\n']])
        for message in ('Error: not logged in', 'dial tcp: lookup api.openai.com: no such host', 'TLS failure',
                        'atlas', 'HTTP/2 401', 'status code: 401', '401 Unauthorized', 'deadline exceeded',
                        'token expired, auth again', '', '   ', 'Σ OFFLINE', 'chatgpt authentication required'):
            self.scenario(f'stderr {message!r}', handshake() + [['err', message + '\n'], ['exit', 1]])
        long_stderr = 'x' * 16380 + ' not logged in'
        self.scenario('stderr cut', handshake() + [['err', long_stderr], ['exit', 1]])
        self.scenario('stderr cut mid word', handshake() + [['err', 'unauthorized ' + 'y' * 20000], ['exit', 1]])
        self.scenario('too many lines', handshake() + [['repeat', ['junk\n', 501]]])
        self.scenario('500 lines', handshake() + [['repeat', ['junk\n', 499]],
                                                  ['out', response({'rateLimits': limits(window(5))})]])
        self.scenario('long line', handshake() + [['repeat', ['x', 300000]]])
        self.scenario('total limit', handshake() + [['repeat', ['y' * 200000 + '\n', 6]]])
        self.scenario('exit at once', [['err', 'boom\n'], ['exit', 1]])
        self.scenario('exit after init', [['read', None], ['out', INIT_OK], ['exit', 0]])

    def test_codex_missing(self):
        self.same('en', '--layout', 'monospace', label='missing')
        self.codex([], mode=0o600)
        self.same('en', '--layout', 'monospace', label='not executable')

    def test_codex_environment(self):
        steps = handshake(response({'rateLimits': limits(window(5))}))
        self.scenario('base', steps)
        home = self.folder/'codex-home'
        home.mkdir(mode=0o700, exist_ok=True)
        link = self.folder/'codex-home-link'
        if not link.exists():
            link.symlink_to(home)
        shared = self.folder/'shared'
        shared.mkdir(exist_ok=True)
        shared.chmod(0o777)
        extra = [{'CODEX_HOME': str(home)}, {'CODEX_HOME': str(link)}, {'CODEX_HOME': str(home) + '/'},
                 {'CODEX_HOME': str(shared)}, {'CODEX_HOME': '../relative'}, {'CODEX_HOME': str(home) + '\u0001'},
                 {'CODEX_HOME': str(self.folder/'missing')}, {'CODEX_HOME': ''},
                 {'CLAUDE_CONFIG_DIR': '../x', 'OPENAI_API_KEY': 'fake'},
                 {'HTTPS_PROXY': 'http://127.0.0.1:9', 'NO_PROXY': 'example.com'}, {'no_proxy': 'x', 'https_proxy': ''},
                 {'USER': 'someone', 'LOGNAME': 'someone', 'LC_ALL': 'C', 'LC_CTYPE': 'UTF-8', 'XDG_CACHE_HOME': '/x'},
                 {'TMPDIR': ''}, {'HOME': ''},
                 # Python's own locale coercion (PEP 538) must not reach the CLI: None removes a variable.
                 {'LANG': None}, {'LANG': 'C'}, {'LC_CTYPE': 'C'}, {'LC_CTYPE': 'C.UTF-8'}, {'LC_CTYPE': 'nonsense'},
                 {'LANG': None, 'LC_CTYPE': 'UTF-8'}, {'LANG': None, 'LC_ALL': ''}, {'LANG': 'en_US'}]
        for values in extra:
            env = {key: value for key, value in dict(self.env, **values).items() if value is not None}
            with self.subTest(env=values):
                self.codex(steps)
                self.same('en', '--layout', 'monospace', env=env, label=f'environment {values}')

    # JSON decoding, directly against Foundation's JSONDecoder

    def test_json_decoder(self):
        probe = self.folder/'json-probe'
        modules = module_cache(self.cache, create=True)
        source = Path(__file__).with_name('parity_json.swift')
        with tempfile.TemporaryDirectory(dir=self.folder) as stage:
            env = {'PATH': '/usr/bin:/bin', 'HOME': str(Path.home()), 'TMPDIR': stage,
                   'CLANG_MODULE_CACHE_PATH': str(modules)}
            subprocess.run(['/usr/bin/xcrun', 'swiftc', '-swift-version', '6', '-module-cache-path', str(modules),
                            str(source), '-o', str(probe)], check=True, env=env, cwd=self.folder,
                           timeout=build_support.BUILD_TIMEOUT)
        corpus = self.folder/'corpus.hex'
        corpus.write_text(''.join(item.hex() + '\n' for item in JSON_CORPUS))
        expected = subprocess.run([probe, corpus], capture_output=True, text=True, check=True, timeout=30).stdout
        actual = json_probe(JSON_CORPUS)
        for document, want, got in zip(JSON_CORPUS, expected.splitlines(), actual):
            self.assertEqual(got, want, document)
        self.assertEqual(len(actual), len(expected.splitlines()))


def json_probe(documents):
    """The Python side of Tests/parity_json.swift: same struct, same output format."""
    import struct
    from agent_quota import fjson as J

    def bits(d):
        return '-' if d is None else format(struct.unpack('<Q', struct.pack('<d', d))[0], 'x')

    def scalars(s):
        return '-' if s is None else '.'.join(format(ord(c), 'x') for c in s)

    def window(value):
        o = J.as_object(value)
        return (J.required(o, 'usedPercent', J.as_double), J.optional(o, 'windowDurationMins', J.as_int),
                J.optional(o, 'resetsAt', J.as_double))

    lines = []
    for data in documents:
        try:
            t = J.as_object(J.loads(data))
            fields = [J.optional(t, 'id', J.as_int), J.optional(t, 'i', J.as_int), J.optional(t, 'n', J.as_double),
                      J.optional(t, 'method', J.as_string), J.optional(t, 's', J.as_string), J.optional(t, 'w', window),
                      J.optional(t, 'm', lambda v: [(k, J.as_int(x)) for k, x in J.as_object(v).items()]),
                      J.optional(t, 'a', lambda v: [J.as_int(x) for x in J.as_array(v)])]
        except J.JSONError:
            lines.append('fail')
            continue
        id_, i, n, method, s, w, m, a = fields
        lines.append('ok id={} i={} n={} method={} s={} w={} m={} a={}'.format(
            '-' if id_ is None else id_, '-' if i is None else i, bits(n), scalars(method), scalars(s),
            '-' if w is None else f'{bits(w[0])}/{"-" if w[1] is None else w[1]}/{bits(w[2])}',
            '-' if m is None else ','.join(sorted(f'{scalars(k)}={v}' for k, v in m)),
            '-' if a is None else ','.join(map(str, a))))
    return lines


JSON_CORPUS = [
    b'{"s":"x",}', b'{"a":[1,2,]}', b'{"a":[,1]}', b'{,}', b'{"s":"x",,}', b'{"a":[1,,2]}', b'{"m":{"a":1,}}',
    b'{"w":{"usedPercent":1,},"s":"x"}', b'{"i":01}', b'{"i":+1}', b'{"n":.5}', b'{"n":1.}', b'{"n":-}', b'{"n":1e}',
    b'{"n":0x10}', b'{"n":-0}', b'{"n":1E5}', b'{"n":1e+5}', b'{"n":-1.5e-3}', b'{"n":123456789012345678901234567890}',
    b'{"n":1e400}', b'{"n":-1e400}', b'{"n":1e-400}', b'{"n":NaN}', b'{"n":Infinity}', b'{"n":-Infinity}', b'{"n":nan}',
    b'{"i":1.0}', b'{"i":1.5}', b'{"i":1e2}', b'{"i":-0}', b'{"i":-0.0}', b'{"i":9223372036854775807}',
    b'{"i":9223372036854775808}', b'{"i":-9223372036854775808}', b'{"i":-9223372036854775809}',
    b'{"i":9.223372036854775807e18}', b'{"i":1e19}', b'{"i":10e-1}', b'{"i":0.1e1}', b'{"i":100e-2}',
    b'{"i":9007199254740993}', b'{"i":9007199254740993.0}', b'{"i":true}', b'{"i":"1"}', b'{"i":null}', b'{"n":true}',
    b'{"n":"1"}', b'{"n":null}', b'{"n":1}', b'/*c*/{"s":"x"}', b'{"s":"x"}//c', b"{'s':'x'}", b'{s:"x"}',
    b'{"s":"a\tb"}', b'{"s":"a\nb"}', b'{"s":"a\x01b"}', b'{"s":"a\x7fb"}', b'{"s":"a\x1fb"}', b'{"s":"\\x"}',
    b'{"s":"\\\'"}', b'{"s":"\\/"}', b'{"s":"\\u00e9"}', b'{"s":"\\uD83D\\uDE00"}', b'{"s":"\\udc00"}', b'{"s":"\\ud83d"}',
    b'{"s":"\\ud83dx"}', b'{"s":"\\ud83d\\u0041"}', b'{"s":"\\ud83d\\ud83d\\ude00"}', b'{"s":"\\u12"}', b'{"s":"\\uzzzz"}',
    b'{\x0c"s":"x"}', b'{\x0b"s":"x"}', b'{\xc2\xa0"s":"x"}', b'\t{"s":"x"}\t', b'{"s":"x"}\n\n', b'{"s":"\xff"}',
    b'{"s":"\xc3"}', b'{"s":"\xc0\xaf"}', b'{"s":"\xed\xa0\x80"}', b'\xef\xbb\xbf{"s":"x"}', b'{"s":"x"}x',
    b'{"s":"x"} {}', b'{"s":"x"}]', b'', b' ', b'null', b'{}', b'[]', b'"x"', b'{"s":"a","s":"b"}', b'{"s":"a","s":1}',
    b'{"s":1,"s":"a"}', '{"m":{"\u00e9":1,"e\u0301":2}}'.encode(), '{"m":{"e\u0301":1,"\u00e9":2}}'.encode(), b'{"\\u0073":"x"}',
    b'{"w":{"usedPercent":1,"windowDurationMins":null}}', b'{"w":{"usedPercent":null}}', b'{"w":{}}', b'{"w":[]}',
    b'{"w":null}', b'{"w":1}', b'{"m":[]}', b'{"m":{"a":"1"}}', b'{"m":{"a":null}}', b'{"method":3}',
    b'{"method":null}', b'{"method":"x"}', b'{"n":1.7976931348623157e308}', b'{"n":1.7976931348623159e308}',
    b'{"n":2e-324}', b'{"n":5e-324}', b'{"i":1e0}', b'{"i":-1e0}', b'{"i":1e-0}', b'{"i":0e5}', b'{"i":00}',
    b'{"n":-01}', b'{"n":1.0e+}', b'{"s":"x"}\x00', b'{"s":"x"}\r\n', b'{"s" : "x" , "i" : 1 }', b'{"a":[1, 2 ,3 ]}',
    b'{"a":[]}', b'{"a":[null]}', b'{"a":[1.0,2e0]}', b'{"s":"\\b\\f\\n\\r\\t\\"\\\\"}', b'{"s":"\xe2\x80\xa8"}',
    b'{"a":[1]}garbage', b'{"s":"x"', b'{"s":', b'{"s"}', b'{"i":1}}', b'{"S":"x"}', b'{"s":"x","S":"y"}',
    b'{"n":0.1}', b'{"n":-0.0}', b'{"n":1e-5}', b'{"n":12345678901234567890.5}', b'{"i":1.0e1}',
    b'{"i":-9223372036854775808.0}', b'{"i":9223372036854775807.0}', b'{"i":4611686018427387904e1}',
    b'{"x":[1,{"y":[2,]},]}', b'{"x":{"y":1,},"s":"z"}', b'{"x":tru}', b'{"x":True}', b'{"x":nul}',
    b'{"x":undefined}', b'{"x":1 2}', b'{"x":"a" "b"}', b'{"x":[1 2]}', b'{"x":-}', b'{"x":--1}', b'{"x":1e1.5}',
    b'{"x":1ee1}', b'{"x":0.}', b'{"x":.0}', b'{"x":"\\ud800","s":"ok"}', b'{"x":"\\q","s":"ok"}',
    b'{"x":"a\tb","s":"ok"}', b'{"x":"\xff","s":"ok"}', b'{"x":01,"s":"ok"}', b'{"x":+1,"s":"ok"}',
    b'{"x":-0.,"s":"ok"}', b'{"x":1e400,"s":"ok"}', b'{"x":[1,],"s":"ok"}', b'{"x":"\\u00zz","s":"ok"}',
    b'{"x":tRUE,"s":"ok"}', b'{"\\ud800":1,"s":"ok"}', b'{"x":Infinity,"s":"ok"}', b'{"x":NaN,"s":"ok"}',
    b'{"x":"\\u0000","s":"ok"}', b'{"x":1.5.5,"s":"ok"}', b'{"x":-,"s":"ok"}', b'{"x":e5,"s":"ok"}',
    b'{"x":E5,"s":"ok"}', b'{"x":-e,"s":"ok"}', b'{"x":0x1,"s":"ok"}', b'{"x":"\xc0\xaf","s":"ok"}',
    b'{"x\xff":1,"s":"ok"}', b'{"x":"\\uDC00\\uD800","s":"ok"}', b'{"s":"ok","s":"\\ud800"}', b'{"s":"ok","s":"\\q"}',
    b'{"s":"ok","s":01}', b'{"s":"ok","s":-}', b'{"s":"ok",}', b'{"s":"ok"  ,  }', b'{"s":"ok",\n}', b'[1,]',
    b'{"a":[1,]}', b'{"a":[1 ,]}', b'{"i":9223372036854775806.0}', b'{"i":9223372036854775000.0}',
    b'{"i":922337203685477580e1}', b'{"i":-922337203685477580.0e1}', b'{"i":1234567890123456789.0}',
    b'{"i":123456789012345678.0}', b'{"i":1e18}', b'{"i":9e18}', b'{"i":9.2e18}', b'{"i":-9e18}', b'{"i":4.5e15}',
    b'{"i":0.5e1}', b'{"i":25e-1}', b'{"i":1.00000000000000000001}', b'{"i":100000000000000000001e-20}',
    b'{"i":12345678901234567.0}', b'{"i":12345678901234567.5}', b'{"i":9007199254740993.5}', b'{"i":1.0000000000000001}',
    b'{"i":-1.0}', b'{"i":-1.5}', b'{"i":2.0000000000000004}', b'{"i":1e-1}', b'{"i":0.0}', b'{"i":0e0}',
    b'{"i":-0e0}', b'{"i":5e-1}', b'{"i":1E2}', b'{"i":1e+2}', b'{"i":123.000}', b'{"i":1.23e2}', b'{"i":1.234e2}',
    b'{"i":7e18}', b'{"i":9.223372036854775e18}', b'{"i":-9.223372036854775e18}', b'{"i":9.2233720368547758e18}',
    b'{"i":4611686018427387904.0}', b'{"i":4611686018427387903.0}', b'{"i":2305843009213693952.0}',
    b'{"i":1152921504606846976.0}', b'{"i":1152921504606846977.0}', b'{"i":288230376151711745.0}',
    b'{"i":36028797018963969.0}', b'{"i":18014398509481985.0}', b'{"n":1e-320}', b'{"n":0e-400}', b'{"n":0.000}',
    b'{"n":-0e5}', b'{"n":1e-324}', b'{"n":3e-324}', b'{"n":2.5e-324}', b'{"n":2.4703282292062328e-324}',
    b'{"n":2.4703282292062327e-324}', b'{"n":1.7976931348623158e308}', b'{"n":1.79769313486231580793e308}',
    b'{"n":01.5}', b'{"n":1.5e01}', b'{"n":1.5e001}', b'{"n":100000000000000000000000}', b'{"n":0.30000000000000004}',
    b'{"n":1E+0}', b'{"n":-1E-0}', b'{"x":01}', b'{"x":"a\x01b"}', b'{"x":"\xed\xa0\x80"}',
    b'{"x":' + b'[' * 511 + b']' * 511 + b'}', b'{"x":' + b'[' * 512 + b']' * 512 + b'}',
    b'{"x":' + b'{"y":' * 511 + b'1' + b'}' * 511 + b'}', b'{"x":' + b'{"y":' * 512 + b'1' + b'}' * 512 + b'}',
]


class SyncTests(unittest.TestCase):
    """py/SYNCED_FROM names the last Swift commit whose Sources/ the port matches."""

    def test_every_swift_change_is_ported(self):
        synced = (PY/'SYNCED_FROM').read_text().split()[0]
        try:
            known = subprocess.run(['git', '-C', str(ROOT), 'cat-file', '-e', synced + '^{commit}'],
                                   capture_output=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            self.skipTest('git unavailable')
        if known.returncode != 0:
            self.skipTest('history unavailable (shallow clone)')
        log = subprocess.run(['git', '-C', str(ROOT), 'log', '--format=%h %s', f'{synced}..HEAD', '--', 'Sources'],
                             capture_output=True, text=True, check=True, timeout=30).stdout
        self.assertEqual(log, '', 'Swift changes not yet ported to py/ (port them, run Tests/test_parity.py, '
                                  'then set py/SYNCED_FROM to the newest commit):\n' + log)

    def test_constants_match_build_support(self):
        from agent_quota import constants
        self.assertEqual(constants.VERSION, build_support.VERSION)
        for name in ('CODEX_SECONDS', 'CLAUDE_SECONDS', 'AUTH_SECONDS', 'AGY_SECONDS'):
            self.assertEqual(getattr(constants, name), getattr(build_support, name), name)


if __name__ == '__main__':
    unittest.main()
