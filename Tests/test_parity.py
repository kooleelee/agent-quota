"""Swift ↔ Python parity for the port on branch rewrite/python (py/README.md).

Three layers, from fine to coarse:
- ProbeTests run Tests/parity_probe.swift (the real Swift functions) and Tests/parity_probe.py on the
  corpora in Tests/parity_corpus.py; every line must match.
- ParityTests run the Swift fixtures build and the Python port with the same fake CLIs, arguments,
  environment and MCP input. Output must be byte-identical, and each fake CLI must see the same
  arguments, folder, environment and stdin.
- PythonRuntimeTests run Tests/test_runtime.py, written for the Swift build, against the Python port.

A cold Swift module cache makes the first build take 2–3 minutes. Set AGENT_QUOTA_SWIFT_CACHE to a
private folder kept between runs (created with mode 700) to reuse it; CI builds from scratch.
"""
from concurrent.futures import ThreadPoolExecutor
import difflib
import fcntl
import hashlib
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parent.parent
PY = ROOT/'py'
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(PY))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_support  # noqa: E402
from build_support import VERSION, compile_swift, module_cache  # noqa: E402
import parity_corpus  # noqa: E402
import test_runtime  # noqa: E402

PYTHON = os.environ.get('AGENT_QUOTA_PARITY_PYTHON', sys.executable)

LAUNCHER = '''#!{python} -I -X utf8
import sys
sys.path.insert(0, {package!r})
from agent_quota.cli import main
sys.exit(main(sys.argv[1:], fixtures=True))
'''

# A fake codex, claude or agy. sh records what the CLI sees before any interpreter can add variables.
STUB = '''#!/bin/sh
here=$(dirname "$0")
name=$(basename "$0")
/usr/bin/env | /usr/bin/sort >> "$here/$name.env"
pwd >> "$here/$name.cwd"
printf '%s\\n' "$0" "$@" >> "$here/$name.argv"
exec {python} -I -X utf8 "$here/fake_cli.py" "$name" "$@"
'''

FAKE_CLI = r'''import json, os, sys, time
here = os.path.dirname(os.path.abspath(__file__))
name = sys.argv[1]
with open(os.path.join(here, name + '.scenario.json')) as f:
    scenario = json.load(f)
if isinstance(scenario, dict):
    scenario = scenario.get('auth' if sys.argv[2:3] == ['auth'] else 'main', [])
received = []
def save():
    # Atomic: the client may stop this process at any moment once it has what it needs.
    path = os.path.join(here, name + '.stdin')
    with open(path + '.tmp', 'w') as f:
        json.dump(received, f)
    os.replace(path + '.tmp', path)
def write(fd, data):
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view):]
for op, arg in scenario:
    if op == 'read':
        line = sys.stdin.buffer.readline()
        received.append(line.decode('utf-8', 'surrogateescape'))
        save()
        if not line:
            break
    elif op == 'out':
        write(1, arg.encode('utf-8', 'surrogatepass'))
    elif op == 'hex':
        write(1, bytes.fromhex(arg))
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

CLIS = ('codex', 'claude', 'agy')
INIT_OK = '{"jsonrpc":"2.0","id":1,"result":{}}\n'
BUILD = {}


def setUpModule():
    """Builds the Swift fixtures binary and the probe at the same time. With AGENT_QUOTA_SWIFT_CACHE,
    both are kept there, keyed by their inputs, so parallel test processes build them once."""
    if sys.platform != 'darwin':
        return
    temp = tempfile.TemporaryDirectory(prefix='quota parity ')
    unittest.addModuleCleanup(temp.cleanup)
    folder = Path(temp.name).resolve()
    cache = os.environ.get('AGENT_QUOTA_SWIFT_CACHE')
    cache = Path(cache).resolve() if cache else folder
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    module_cache(cache, create=True)
    inputs = hashlib.sha256()
    for path in [*build_support.SOURCES, Path(__file__).with_name('parity_probe.swift'), ROOT/'build_support.py',
                 ROOT/'plugin.yaml']:
        inputs.update(path.read_bytes())
    built = cache/f'parity-{inputs.hexdigest()[:16]}'
    with open(cache/'parity.lock', 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not (built/'done').exists():
            built.mkdir(mode=0o700, exist_ok=True)
            with ThreadPoolExecutor(2) as pool:
                swift = pool.submit(compile_swift, built/'agent-quota', cache, mode='fixtures')
                probe = pool.submit(build_probe, built/'parity-probe', cache)
                swift.result()
                probe.result()
            (built/'done').write_text('')
    for name in ('agent-quota', 'parity-probe'):
        shutil.copy2(built/name, folder/name)
    BUILD.update(folder=folder, cache=cache, swift=folder/'agent-quota', probe=folder/'parity-probe')


def build_probe(target, cache):
    modules = module_cache(cache, create=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as stage:
        sources = [*build_support.COMMON, Path(__file__).with_name('parity_probe.swift'),
                   build_support.generate_version(stage)]
        env = {'PATH': '/usr/bin:/bin', 'HOME': str(Path.home()), 'TMPDIR': stage, 'CLANG_MODULE_CACHE_PATH': str(modules)}
        subprocess.run(['/usr/bin/xcrun', 'swiftc', '-swift-version', '6', '-O', '-wmo', '-module-cache-path', modules,
                        *sources, '-o', target], check=True, cwd=ROOT, env=env, timeout=build_support.BUILD_TIMEOUT)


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


def later(seconds):
    return time.time() + seconds


def iso(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def steady_minute():
    """Both builds print countdowns in minutes: start a pair of runs well inside a minute."""
    second = time.time() % 60
    if second > 50:
        time.sleep(61 - second)


@unittest.skipUnless(sys.platform == 'darwin', 'macOS Swift runtime')
class ProbeTests(unittest.TestCase):
    def compare(self, mode, items, env):
        folder = BUILD['folder']
        corpus = folder/f'corpus-{mode}-{env.get("TZ", "system").replace("/", "_")}.txt'
        corpus.write_text(''.join(parity_corpus.encode(item) + '\n' for item in items))
        with ThreadPoolExecutor(2) as pool:
            swift = pool.submit(subprocess.run, [BUILD['probe'], mode, corpus], capture_output=True, text=True,
                                env=env, timeout=120)
            python = pool.submit(subprocess.run, [PYTHON, '-I', '-X', 'utf8', Path(__file__).with_name('parity_probe.py'),
                                                  mode, corpus], capture_output=True, text=True, env=env, timeout=120)
            swift, python = swift.result(), python.result()
        self.assertEqual(python.stderr, '', mode)
        expected, actual = swift.stdout.splitlines(), python.stdout.splitlines()
        self.assertEqual(len(expected), len(items), (mode, swift.stderr))
        for item, want, got in zip(items, expected, actual):
            self.assertEqual(got, want, f'{mode}: {parity_corpus.encode(item)[:300]}')
        self.assertEqual(len(actual), len(expected), mode)

    def test_corpora(self):
        env = {'PATH': '/usr/bin:/bin', 'HOME': str(BUILD['folder']), 'LANG': 'en_US.UTF-8', 'TZ': 'America/Los_Angeles'}
        corpora = parity_corpus.corpora()
        jobs = [(mode, items, env) for mode, items in corpora.items()]
        # The local time zone matters only to reset times without a zone.
        for zone in ('Asia/Shanghai', 'Europe/London', 'Pacific/Chatham', 'EST', 'bogus', None):
            zoned = {key: value for key, value in dict(env, TZ=zone).items() if value is not None}
            jobs += [('reset', corpora['reset'], zoned), ('claude', corpora['claude'], zoned)]
        with ThreadPoolExecutor(4) as pool:
            futures = [(mode, env, pool.submit(self.run_job, mode, items, env)) for mode, items, env in jobs]
            for mode, env, future in futures:
                with self.subTest(mode=mode, tz=env.get('TZ')):
                    error = future.result()
                    if error:
                        self.fail(error)

    def run_job(self, mode, items, env):
        try:
            self.compare(mode, items, env)
        except AssertionError as error:
            return str(error)[:4000]
        return None


@unittest.skipUnless(sys.platform == 'darwin', 'macOS Swift runtime')
class ParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = BUILD['folder']/'e2e'
        cls.folder.mkdir(exist_ok=True)
        cls.swift = cls.folder/'agent-quota'
        if not cls.swift.exists():
            os.link(BUILD['swift'], cls.swift)
        cls.python = cls.folder/'agent-quota-python'
        cls.python.write_text(LAUNCHER.format(python=PYTHON, package=str(PY)))
        cls.python.chmod(0o700)
        (cls.folder/'fake_cli.py').write_text(FAKE_CLI)
        cls.env = dict(HOME=str(cls.folder), TMPDIR=str(cls.folder), PATH='/usr/bin:/bin', LANG='en_US.UTF-8',
                       TZ='America/Los_Angeles')
        for binary in (cls.swift, cls.python):
            version = subprocess.run([binary, '--version'], env=cls.env, capture_output=True, text=True, timeout=30)
            if version.stdout != f'Agent Quota {VERSION} [offline]\n':
                raise RuntimeError(f'Expected an offline build: {binary}: {version.stdout!r} {version.stderr!r}')

    def setUp(self):
        for name in CLIS:
            for suffix in ('', '.scenario.json'):
                (self.folder/(name + suffix)).unlink(missing_ok=True)

    def fake(self, name, steps, mode=0o700):
        stub = self.folder/name
        stub.write_text(STUB.format(python=shlex.quote(PYTHON)))
        stub.chmod(mode)
        (self.folder/f'{name}.scenario.json').write_text(json.dumps(steps))

    def codex(self, steps, mode=0o700):
        self.fake('codex', steps, mode)

    def run_one(self, binary, args, env, data=None):
        records = [f'{name}.{kind}' for name in CLIS for kind in ('env', 'cwd', 'argv', 'stdin')]
        for record in records:
            (self.folder/record).unlink(missing_ok=True)
        p = subprocess.run([str(binary), *args], env=env, input=data, capture_output=True, timeout=120)
        seen = {}
        for record in records:
            path = self.folder/record
            seen[record] = path.read_text(errors='surrogateescape') if path.exists() else None
        return p.returncode, p.stdout, p.stderr, seen

    def same(self, *args, env=None, label=None, data=None, unordered=False):
        """Runs both builds with `args`; returns the shared stdout text."""
        env = self.env if env is None else env
        steady_minute()
        swift = self.run_one(self.swift, args, env, data)
        python = self.run_one(self.python, args, env, data)
        name = label or ' '.join(args) or '(no arguments)'
        for part, a, b in zip(('status', 'stdout', 'stderr'), swift[:3], python[:3]):
            if unordered and part == 'stdout':
                a, b = sorted(a.splitlines(True)), sorted(b.splitlines(True))
                a, b = b''.join(a), b''.join(b)
            if a != b:
                diff = '\n'.join(difflib.unified_diff(
                    a.decode('utf-8', 'replace').splitlines() if isinstance(a, bytes) else [repr(a)],
                    b.decode('utf-8', 'replace').splitlines() if isinstance(b, bytes) else [repr(b)],
                    'swift', 'python', lineterm=''))
                self.fail(f'{name}: {part} differs\n{diff}\nswift  {a[:3000]!r}\npython {b[:3000]!r}')
        for record in swift[3]:
            if swift[3][record] != python[3][record]:
                diff = '\n'.join(difflib.unified_diff(str(swift[3][record]).splitlines(),
                                                      str(python[3][record]).splitlines(), 'swift', 'python', lineterm=''))
                self.fail(f'{name}: {record} differs\n{diff}')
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
                 ('en-123456789',), ('en\n',), ('zh\u00a0',), ('ｚｈ',), ('--layout', '--layout'), ('--Version',),
                 ('--mcp', '--layout', 'bad'), ('--mcp', 'en'), ('--version', '--layout', 'chat'), ('zh\udcff',),
                 ('\udcffzh',), ('utf',), ('autoo',)]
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
                 {'LANG': 'UTF-8', 'LC_MESSAGES': 'zh'}, {'LANG': '\u3000zh'},
                 # Locales without a codeset stop Python 3.9 at startup unless it runs with -X utf8.
                 {'LANG': 'en_US'}, {'LANG': 'de_DE', 'LC_CTYPE': 'ja_JP'}, {'LC_ALL': 'zh_TW'}]
        for extra in cases:
            with self.subTest(env=extra):
                self.same(env=dict(base, **extra), label=f'language {extra}')

    # Codex

    def test_codex_formats(self):
        # Reset times are relative to each scenario's start; steady_minute() keeps both runs in one minute.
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
                              ('20 s', lambda: later(20)), ('1 h', lambda: later(3630)), ('120 d', lambda: later(120 * 86400))):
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
            'float ids': ['{"jsonrpc":"2.0","id":1.0,"result":{}}\n', '{"jsonrpc":"2.0","id":2e0,"result":{%s}}\n' % good],
            'duplicate keys': ['{"id":1,"id":2,"result":{}}\n', '{"id":2,"result":{%s},"result":null}\n' % good],
            'trailing commas': [INIT_OK, '{"id":2,"result":{"rateLimits":{"primary":{"usedPercent":10,},},},}\n'],
            'unused garbage': [INIT_OK, '{"id":2,"x":"\\q","y":01,"z":-,"w":"\\ud800","result":{%s}}\n' % good],
            'notifications first': [INIT_OK, '{"method":"note","params":{}}\nhello\n[]\n{}\n\n{"id":3,"error":{}}\n'
                                    '{"id":"2","result":{}}\n{"id":2,"result":{%s}}\n' % good],
            'CRLF': [INIT_OK.replace('\n', '\r\n'), '{"id":2,"result":{%s}}\r\n' % good],
            'no final newline': [INIT_OK, '{"id":2,"result":{%s}}' % good],
            'BOM': [INIT_OK, '\ufeff{"id":2,"result":{%s}}\n' % good],
            'deep unused 63': [INIT_OK, '{"id":2,"d":%s,"result":{%s}}\n' % ('[' * 62 + ']' * 62, good)],
            'deep unused 64': [INIT_OK, '{"id":2,"d":%s,"result":{%s}}\n' % ('[' * 63 + ']' * 63, good)],
            'NaN': [INIT_OK, '{"id":2,"result":{"rateLimits":{"primary":{"usedPercent":NaN}}}}\n'],
            'init at EOF': ['{"id":1,"result":{}}', '{"id":2,"result":{%s}}\n' % good],
        }
        for label, (first, second) in lines.items():
            steps = [['read', None], ['out', first], ['read', None], ['read', None], ['out', second],
                     ['err', 'some failure\n']]
            self.scenario(label, steps)
        bad_results = ['{"rateLimits":{"primary":{"usedPercent":"23"}}}', '{"rateLimits":{"primary":{"usedPercent":null}}}',
                       '{"rateLimits":{"primary":{"usedPercent":1e400}}}', '{"rateLimits":{"primary":{}}}',
                       '{"rateLimits":{"primary":{"usedPercent":5,"windowDurationMins":1.5}}}',
                       '{"rateLimits":{"primary":{"usedPercent":5,"resetsAt":"soon"}}}',
                       '{"rateLimits":{"limitName":"\\ud800","primary":{"usedPercent":5}}}', 'null', '[]', '{}', '"x"',
                       '{"rateLimits":null}', '{"rateLimitsByLimitId":{"a":null}}',
                       '{"rateLimits":{"primary":{"usedPercent":5.0000000000000001,"resetsAt":1e300}}}']
        for result in bad_results:
            self.scenario(f'result {result}', [['read', None], ['out', INIT_OK], ['read', None], ['read', None],
                                               ['out', '{"jsonrpc":"2.0","id":2,"result":%s}\n' % result]])

    def test_codex_errors(self):
        errors = ['{"code":-32000,"message":"Unauthorized"}', '{"code":-32601}', '{"code":"E1"}', '{"code":1.5}',
                  '{"message":"request timeout"}', '{"message":"HTTP/1.1 401"}', '{"message":"TLS handshake failed"}',
                  '{"message":"proxy authentication required (HTTP 407)"}', '{"message":5}', '"bad"', '{}']
        for error in errors:
            for request_id in (1, 2):
                line = '{"jsonrpc":"2.0","id":%d,"error":%s}\n' % (request_id, error)
                steps = ([['read', None], ['out', line]] if request_id == 1 else handshake(line))
                self.scenario(f'error {request_id} {error}', steps + [['err', 'Error: not logged in\n']])
        for message in ('Error: not logged in', 'dial tcp: lookup api.openai.com: no such host', 'TLS failure',
                        'atlas', 'HTTP/2 401', '401 Unauthorized', 'token expired, auth again', '', '   ', 'Σ OFFLINE'):
            self.scenario(f'stderr {message!r}', handshake() + [['err', message + '\n'], ['exit', 1]])
        self.scenario('stderr cut', handshake() + [['err', 'x' * 16380 + ' not logged in'], ['exit', 1]])
        self.scenario('stderr cut mid word', handshake() + [['err', 'unauthorized ' + 'y' * 20000], ['exit', 1]])
        self.scenario('too many lines', handshake() + [['repeat', ['junk\n', 501]]])
        self.scenario('500 lines', handshake() + [['repeat', ['junk\n', 499]],
                                                  ['out', response({'rateLimits': limits(window(5))})]])
        self.scenario('long line', handshake() + [['repeat', ['x', 300000]]])
        self.scenario('total limit', handshake() + [['repeat', ['y' * 200000 + '\n', 6]]])
        self.scenario('exit at once', [['err', 'boom\n'], ['exit', 1]])
        self.scenario('exit after init', [['read', None], ['out', INIT_OK], ['exit', 0]])

    def test_missing_and_unusable(self):
        self.same('en', '--layout', 'monospace', label='missing')
        for name in CLIS:
            self.fake(name, [], mode=0o600)
        self.same('en', '--layout', 'monospace', label='not executable')
        for name in CLIS:
            self.fake(name, [], mode=0o722)
        self.same('en', '--layout', 'monospace', label='group and world writable')

    def test_codex_environment(self):
        steps = handshake(response({'rateLimits': limits(window(5))}))
        home = self.folder/'codex-home'
        home.mkdir(mode=0o700, exist_ok=True)
        link = self.folder/'codex-home-link'
        if not link.exists():
            link.symlink_to(home)
        shared = self.folder/'shared'
        shared.mkdir(exist_ok=True)
        shared.chmod(0o777)
        extra = [{}, {'CODEX_HOME': str(home)}, {'CODEX_HOME': str(link)}, {'CODEX_HOME': str(home) + '/'},
                 {'CODEX_HOME': str(shared)}, {'CODEX_HOME': '../relative'}, {'CODEX_HOME': str(home) + '\u0001'},
                 {'CODEX_HOME': str(self.folder/'missing')}, {'CODEX_HOME': ''}, {'CODEX_HOME': str(home) + '/../codex-home'},
                 {'CLAUDE_CONFIG_DIR': '../x', 'OPENAI_API_KEY': 'fake'}, {'CLAUDE_CONFIG_DIR': str(home)},
                 {'HTTPS_PROXY': 'http://127.0.0.1:9', 'NO_PROXY': 'example.com'}, {'no_proxy': 'x', 'https_proxy': ''},
                 {'USER': 'someone', 'LOGNAME': 'someone', 'LC_ALL': 'C', 'LC_CTYPE': 'UTF-8', 'XDG_CACHE_HOME': '/x'},
                 {'TMPDIR': ''}, {'HOME': ''}, {'PATH': '/opt/nowhere:/usr/bin'}, {'LANG': '\udcff'},
                 # Python's own locale coercion (PEP 538) must not reach the CLI: None removes a variable.
                 {'LANG': None}, {'LANG': 'C'}, {'LC_CTYPE': 'C'}, {'LC_CTYPE': 'C.UTF-8'}, {'LC_CTYPE': 'nonsense'},
                 {'LANG': None, 'LC_CTYPE': 'UTF-8'}, {'LANG': None, 'LC_ALL': ''}, {'LANG': 'en_US'}]
        for values in extra:
            env = {key: value for key, value in dict(self.env, **values).items() if value is not None}
            with self.subTest(env=values):
                self.codex(steps)
                self.fake('claude', {'main': [['out', claude_usage('Current session: 5% used')]]})
                self.fake('agy', [['out', agy_usage([gemini_bucket('a', 0.5, '5h')])]])
                self.same('en', '--layout', 'monospace', env=env, label=f'environment {values}')

    # Claude Code

    def claude(self, label, scenario, layouts=False, env=None):
        self.fake('claude', scenario if isinstance(scenario, dict) else {'main': scenario})
        return self.same_layouts(label, env) if layouts else self.same('en', '--layout', 'monospace', env=env, label=label)

    def test_claude(self):
        text = ('Current session: 23% used · resets 3pm (America/Los_Angeles)\n'
                'Current week (all models): 41.5% used · resets Jan 20, 9am (America/Los_Angeles)\n'
                'Current week (Opus): 100% used - resets 11:30pm (Europe/Paris)\n'
                'Current week (Experimental Model A): 7% used\n')
        self.claude('usage', [['out', claude_usage(text)]], layouts=True)
        self.claude('overage', [['out', claude_usage(text + "You're now using your overages.\n")]], layouts=True)
        self.claude('local zone', [['out', claude_usage('Current session: 5% used · resets 11pm')]])
        for zone in ('Asia/Shanghai', 'Pacific/Chatham', 'UTC'):
            self.claude(f'local zone {zone}', [['out', claude_usage('Current session: 5% used · resets 11pm')]],
                        env=dict(self.env, TZ=zone))
        self.claude('model call', [['out', claude_usage(text, num_turns=1)]], layouts=True)
        self.claude('cost', [['out', claude_usage(text, total_cost_usd='0.5')]])
        self.claude('not logged in', [['out', claude_usage('Not logged in · Please run /login')]])
        self.claude('unavailable', [['out', claude_usage('Usage is temporarily unavailable.')]])
        self.claude('expired login', [['out', claude_usage(text, credential_expires_at=iso(later(-60)))]])
        self.claude('expiring login', [['out', claude_usage('nothing', credential_expires_at=iso(later(86400)))]])
        self.claude('logged out', {'main': [['err', 'Error: something broke\n'], ['exit', 1]],
                                   'auth': [['out', '{"loggedIn":false}\n']]})
        self.claude('logged in', {'main': [['err', 'Error: something broke\n'], ['exit', 1]],
                                  'auth': [['out', 'noise\n{"loggedIn":true}\n']]})
        self.claude('auth garbage', {'main': [['exit', 1]], 'auth': [['out', '{"loggedIn":"no"}'], ['exit', 3]]})
        self.claude('network', {'main': [['err', 'dial tcp: no such host\n'], ['exit', 1]]})
        self.claude('stderr cut', {'main': [['err', 'z' * 16390 + ' timed out'], ['exit', 1]]})
        self.claude('stdout only', {'main': [['out', 'plain failure: connection refused'], ['exit', 2]]})
        self.claude('invalid', [['out', 'not json at all']])
        self.claude('too large', [['repeat', ['x', 262_145]], ['sleep', 30]])
        self.claude('invalid UTF-8', [['hex', (claude_usage(text) + '\n').encode().hex() + 'fffe0a']])
        self.claude('model call after invalid UTF-8',
                    [['hex', (claude_usage(text) + '\n').encode().hex() + 'fffe0a' + b'{"num_turns":1}'.hex()]])

    def test_claude_pause_in_mcp(self):
        """The pause after a model call lasts for the whole MCP process."""
        self.fake('claude', {'main': [['out', claude_usage('Current session: 5% used', num_turns=2)]]})
        call = '{"jsonrpc":"2.0","id":%d,"method":"tools/call","params":{"name":"acc_usage","arguments":{"language":"en"}}}\n'
        data = (call % 1).encode()
        self.same('--mcp', data=data, label='pause 1')
        # The second call in a later batch reuses the paused provider.
        self.same('--mcp', data=(call % 1).encode() + (call % 2).encode(), label='pause 2', unordered=True)

    # Antigravity

    def agy(self, label, steps, layouts=False):
        self.fake('agy', steps)
        return self.same_layouts(label) if layouts else self.same('en', '--layout', 'monospace', label=label)

    def test_agy(self):
        buckets = [gemini_bucket('a', 0.4, '5h', iso(later(3 * 3600 + 30))), gemini_bucket('b', 1, 'weekly'),
                   gemini_bucket('c', 0.25, 'daily', iso(later(-60))), gemini_bucket('d', 0.5, '90m'),
                   gemini_bucket('e', 0.5, 'monthly', name='Monthly cap'), gemini_bucket('f', 0.75, '14d', 'soon')]
        self.agy('usage', [['out', agy_usage(buckets)]], layouts=True)
        self.agy('two groups', [['out', json.dumps({'status': 'success', 'command': {'data': {'groups': [
            {'name': 'Gemini 3 Pro', 'buckets': buckets[:2]}, {'name': 'Gemini Flash', 'buckets': buckets[2:]},
            {'name': 'Claude Sonnet', 'buckets': buckets}]}}})]], layouts=True)
        self.agy('logs first', [['out', 'I1206 starting\n' + agy_usage(buckets[:1]) + '\n']])
        self.agy('status error', [['out', json.dumps({'status': 'error', 'message': 'Unauthorized'})]])
        self.agy('exit stderr', [['err', 'I1206 x\n' * 40 + 'E1206 login required\nError: exit status 1\n'], ['exit', 1]])
        self.agy('exit stdout', [['out', json.dumps({'status': 'error', 'error': 'dial tcp: no such host'})], ['exit', 1]])
        self.agy('exit plain', [['out', 'something failed'], ['exit', 1]])
        self.agy('invalid UTF-8', [['hex', agy_usage(buckets[:1]).encode().hex() + 'ff']])
        self.agy('empty', [])
        self.agy('too large', [['repeat', ['x', 1_048_577]], ['sleep', 30]])
        self.agy('no gemini', [['out', json.dumps({'command': {'data': {'groups': [{'name': 'GPT', 'buckets': buckets}]}}})]])

    # MCP

    def mcp(self, label, lines, args=('--mcp',), unordered=False):
        data = b''.join((line if isinstance(line, bytes) else line.encode('utf-8')) for line in lines)
        return self.same(*args, data=data, label=f'mcp {label}', unordered=unordered)

    def test_mcp_protocol(self):
        def req(method, request_id=None, params=None, **extra):
            message = {'jsonrpc': '2.0', 'method': method}
            if request_id is not None:
                message['id'] = request_id
            if params is not None:
                message['params'] = params
            message.update(extra)
            return json.dumps(message, ensure_ascii=False) + '\n'

        self.mcp('handshake', [req('initialize', 1, {'protocolVersion': '2025-06-18'}), req('notifications/initialized'),
                               req('ping', 2), req('tools/list', 3)])
        self.mcp('layout default', [req('tools/list', 'a')], args=('--mcp', '--layout', 'monospace'))
        self.mcp('versions', [req('initialize', i, {'protocolVersion': v}) for i, v in
                              enumerate(['2024-11-05', '1999-01-01', 5, None])] + [req('initialize', 9)])
        self.mcp('ids', [req('ping', i) for i in ('x', 'é\n"\\/', '', 1.0, -0, 2 ** 63 - 1, 1e300, 1.5, True, None, [], {})]
                 + ['{"jsonrpc":"2.0","id":-9223372036854775808,"method":"ping"}\n',
                    '{"jsonrpc":"2.0","id":9223372036854775808,"method":"ping"}\n',
                    '{"jsonrpc":"2.0","id":1e2,"method":"ping"}\n'])
        self.mcp('errors', ['not json\n', '[]\n', '{}\n', '{"jsonrpc":"1.0","id":1,"method":"ping"}\n',
                            '{"jsonrpc":"2.0","id":1}\n', '{"jsonrpc":"2.0","id":1,"method":5}\n', '\n', '  \t\r\n',
                            req('unknown', 1), req('ping', 2, params=[]), req('ping', 3, params=5), req('ping', 4, params=None),
                            '{"jsonrpc":"2.0","id":5,"method":"ping","params":null}\n', '\ufeff' + req('ping', 6),
                            req('ping', 7) .replace('\n', '\r\n'), '{"jsonrpc":"2.0","id":8,"method":"ping"} x\n'])
        self.mcp('tool errors', [req('tools/call', 1, {'name': 'other'}), req('tools/call', 2, {'name': 'acc_usage', 'arguments': []}),
                                 req('tools/call', 3, {'name': 'acc_usage', 'arguments': {'layout': 'wide'}}),
                                 req('tools/call', 4, {'name': 'acc_usage', 'arguments': {'language': 'fr'}}),
                                 req('tools/call', 5, {'name': 'acc_usage', 'arguments': {'extra': 1}}),
                                 req('tools/call', 6, {'name': 'acc_usage', 'arguments': {'layout': 5}}),
                                 req('tools/call', 7, {'arguments': {}}), req('tools/call', 8, None)])
        self.mcp('long line', [b'{"x":"' + b'a' * 1_048_600 + b'"}\n', req('ping', 1), b'x' * 2_000_000, b'\n', req('ping', 2)])
        self.mcp('no final newline', [req('ping', 1).rstrip('\n')])
        self.mcp('long tail', [req('ping', 1), b'y' * 1_048_577])

    def test_mcp_calls(self):
        self.codex(handshake(response({'rateLimits': limits(window(23, 300), window(70, 10080))})))
        self.fake('claude', {'main': [['out', claude_usage('Current session: 5% used\nCurrent week: 10% used')]]})
        self.fake('agy', [['out', agy_usage([gemini_bucket('a', 0.5, '5h')])]])

        def call(request_id, **arguments):
            return json.dumps({'jsonrpc': '2.0', 'id': request_id, 'method': 'tools/call',
                               'params': {'name': 'acc_usage', 'arguments': arguments}}) + '\n'

        self.mcp('one call', [call(1, language='en', layout='monospace')])
        self.mcp('layouts and languages', [call(1, language='zh'), call(2, language='en', layout='chat'),
                                           call(3, layout='monospace'), call('x')], unordered=True)
        self.mcp('default monospace', [call(1, language='en')], args=('--mcp', '--layout', 'monospace'))
        self.mcp('duplicate pending id', [call(1, language='en'), call(1, language='zh')], unordered=True)
        self.mcp('cancelled', [call(1, language='en'), call(2, language='en'),
                               '{"jsonrpc":"2.0","method":"notifications/cancelled","params":{"requestId":1}}\n'],
                 unordered=True)
        self.mcp('cancelled float id', [call(5, language='zh'),
                                        '{"jsonrpc":"2.0","method":"notifications/cancelled","params":{"requestId":5.0}}\n',
                                        call(6, language='zh')], unordered=True)
        self.mcp('null arguments', ['{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"acc_usage","arguments":null}}\n'])


def claude_usage(result, **extra):
    value = {'type': 'result', 'subtype': 'success', 'is_error': False, 'num_turns': 0, 'result': result,
             'total_cost_usd': 0, 'local_command': 'usage'}
    value.update(extra)
    return json.dumps(value, ensure_ascii=False)


def gemini_bucket(bucket_id, fraction, window_name=None, reset=None, name=None):
    value = {'id': bucket_id, 'remaining_fraction': fraction}
    if window_name is not None:
        value['window'] = window_name
    if reset is not None:
        value['reset_time'] = reset
    if name is not None:
        value['name'] = name
    return value


def agy_usage(buckets):
    return json.dumps({'status': 'success', 'command': {'data': {'groups': [{'name': 'Gemini 3 Pro', 'buckets': buckets}]}}})


@unittest.skipUnless(sys.platform == 'darwin', 'macOS Swift runtime')
class PythonRuntimeTests(test_runtime.RuntimeTests):
    """Tests/test_runtime.py, unchanged, against the Python port."""

    @classmethod
    def setUpClass(cls):
        cls.folder = BUILD['folder']/'runtime'
        cls.folder.mkdir(exist_ok=True)
        cls.binary = cls.folder/'agent-quota'
        cls.binary.write_text(LAUNCHER.format(python=PYTHON, package=str(PY)))
        cls.binary.chmod(0o700)
        cls.env = dict(HOME=str(cls.folder), TMPDIR=str(cls.folder), PATH='/usr/bin:/bin', LANG='en_US.UTF-8')
        version = subprocess.check_output([cls.binary, '--version'], env=cls.env, text=True)
        if version.strip() != f'Agent Quota {VERSION} [offline]':
            raise RuntimeError('Expected the offline Python launcher')

    def test_swift(self):
        self.skipTest('Swift unit tests: covered by Tests/test_runtime.py')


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
