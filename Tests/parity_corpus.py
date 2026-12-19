"""Corpora for the probe tests in test_parity.py: mode → list of items, each a list of fields
(str, bytes or None). Both probes run every item; their lines must match."""
import json

NOW = 1_800_000_000.0  # 2027-01-15 08:00 UTC: Thursday, mid-January, outside any DST change
SUMMER = 1_783_000_000.0  # 2026-07-02, near no transition
NEAR_DST = 1_804_900_000.0  # 2027-03-13 in Los Angeles, a day before spring forward


def _json_corpus():
    items = [
        b'{"s":"x",}', b'{"a":[1,2,]}', b'{"i":01}', b'{"i":+1}', b'{"n":.5}', b'{"n":1.}', b'{"n":-}', b'{"n":1e}',
        b'{"n":-0}', b'{"n":1E5}', b'{"n":1e+5}', b'{"n":-1.5e-3}', b'{"n":123456789012345678901234567890}',
        b'{"n":1e400}', b'{"n":-1e400}', b'{"n":1e-400}', b'{"n":NaN}', b'{"n":Infinity}', b'{"n":-Infinity}',
        b'{"i":9223372036854775807}', b'{"i":9223372036854775808}', b'{"i":-9223372036854775808}',
        b'{"i":-9223372036854775809}', b'{"i":18446744073709551615}', b'{"i":18446744073709551616}', b'-0', b'-0.0',
        b'0', b'-', b'1', b' 1 ', b'01', b'1.5e308', b'2e308', b'{"s":"a\tb"}', b'{"s":"a\x7fb"}', b'{"s":"\\x"}',
        b'{"s":"\\/"}', b'{"s":"\\u00e9"}', b'{"s":"\\uD83D\\uDE00"}', b'{"s":"\\udc00"}', b'{"s":"\\ud83d"}',
        b'{"s":"\\ud83dx"}', b'{"s":"\\ud83d\\u0041"}', b'{"s":"\\ud83d\\ud83d\\ude00"}', b'{"s":"\\u12"}',
        b'{"s":"\\uzzzz"}', b'{"s":"\\u0000"}', b'{\x0c"s":"x"}', b'{\xc2\xa0"s":"x"}', b'\t{"s":"x"}\t\r\n',
        b'{"s":"\xff"}', b'{"s":"\xc3"}', b'{"s":"\xc0\xaf"}', b'{"s":"\xed\xa0\x80"}', b'{"s":"\xe2\x82"}',
        b'{"s":"\xf4\x90\x80\x80"}', b'\xef\xbb\xbf{"s":"x"}', b'{"s":"x"}x', b'{"s":"x"} {}', b'', b' ', b'null',
        b'true', b'false', b'tru', b'nul', b'{}', b'[]', b'[ ]', b'{ }', b'"x"', b'"a\\', b'"\\', b'"',
        b'{"s":"a","s":"b"}', '{"m":{"\u00e9":1,"e\u0301":2}}'.encode(), b'{"\\u0073":"x","s":"y"}',
        b'{"a":[1, 2 ,3 ]}', b'{"s":"\\b\\f\\n\\r\\t\\"\\\\"}', b'{"s":"\xe2\x80\xa8"}', b'{"x":1 2}', b'[1,]',
        b'{"x":1e1.5}', b'{"x":0x1}', b'{"x":"\\uDC00\\uD800"}', b'{"x":"\\uD800\\uDC00"}', b'{"x":"\\uDBFF\\uDFFF"}',
        b'{"i":1.0}', b'{"i":1e2}', b'{"i":9007199254740993}', b'{"i":12345678901234567890.5}', b'[1,{"a":[2,{}]}]',
        b'{"a":"\\uD83D\\uDE00\xf0\x9f\x98\x80\\u00e9"}', b'{"a" : "b" , "c" : [ true , false , null ] }',
        b'\n\n{"x":1}\n', b'{"x":1}\x00', b'\x00', b'{"\xff":1}', b'{"x":"\\U0041"}', b'{"x":"\\u004G"}',
        b'{"x":-01}', b'{"x":-1.e5}', b'{"x":1.5E-0}', b'{"x":1E+00}', b'{"x":4.9e-324}', b'{"x":2.5e-324}',
        b'{"x":1.7976931348623157e308}', b'{"x":1.7976931348623159e308}', b'{"x":0.1e1}', b'{"x":100e-2}',
    ]
    for depth in (62, 63, 64, 65, 100):
        items.append(b'[' * depth + b']' * depth)
        items.append(b'[' * depth + b'1' + b']' * depth)
        items.append(b'{"a":' * depth + b'1' + b'}' * depth)
        items.append(b'{"a":' * depth + b'{}' + b'}' * depth)
    items.append(b'[' * 2000 + b']' * 2000)
    return [[item] for item in items]


def _escape_corpus():
    texts = ['', 'plain', 'quote " and \\ backslash', '/ slash', 'tab\tnew\nline\rret', '\x00\x01\x1f\x7f', '\b\f',
             'é 中文 🙂', '\u2028\u2029', 'Agent Quota · 剩余额度\n𝟷𝟸 ⣿⣿']
    return [[text] for text in texts]


def _iso_corpus():
    texts = ['2026-12-15T08:00:00Z', '2026-12-15T08:00:00z', '2026-12-15t08:00:00Z', '2026-12-15 08:00:00Z',
             '2026-12-15T08:00:00.5Z', '2026-12-15T08:00:00.123456789Z', '2026-12-15T08:00:00.Z',
             '2026-12-15T08:00:00+08:00', '2026-12-15T08:00:00-0530', '2026-12-15T08:00:00+08', '2026-12-15T08:00:00+8:00',
             '2026-12-15T08:00:00+24:00', '2026-12-15T08:00:00+23:59', '2026-12-15T08:00:00+08:60', '2026-12-15T08:00:00',
             '  2026-12-15T08:00:00Z \n', '2026-02-29T00:00:00Z', '2024-02-29T00:00:00Z', '2026-13-01T00:00:00Z',
             '2026-12-15T24:00:00Z', '2026-12-15T23:59:60Z', '0000-01-01T00:00:00Z', '0001-01-01T00:00:00Z',
             '9999-12-31T23:59:59Z', '1970-01-01T00:00:00Z', '1969-12-31T23:59:59.999Z', '2026-12-15T08:00:00ZZ',
             '2026-12-15T08:00:00+08:00x', '+2026-12-15T08:00:00Z', '2026/12/15T08:00:00Z', '２０２６-12-15T08:00:00Z',
             '2026-12-15T08:00:00.000000000000000000001Z', '2026-12-15T08:00:00,5Z', '2026-1-15T08:00:00Z', '',
             '2026-12-15T08:00:00.5+01:00', '2026-12-15T08:00:00-00:00', '2026-12-15T08:00:00+0000']
    return [[text] for text in texts]


CLASSIFY = ['', 'ab', 'Unauthorized', 'unauthorized proxy 407', 'unauthorized proxy', '407 unauthorized',
            'HTTP 401', 'HTTP/1.1 401 Unauthorized', 'http2 401', 'https://x.example/v1 401', 'status: 401',
            'status code: 401', 'Status Code = 401', 'statuscode 401', 'error 401', '401', 'x401', '4010',
            'status 4011', 'status_401', 'token expired', 'login expired', 'auth expired', 'authority expired',
            'authority auth expired', 'expired', 'login', 'not logged in', 'Not Authenticated', 'unauthenticated',
            'invalid_grant', 'run /login', 'token revoked', 'reached its time limit', 'sign in', 'design in',
            'Please Sign In', 'login required', 'account authentication required', 'chatgpt authentication required',
            'proxy authentication required', 'context deadline exceeded', 'deadline exceeded', 'i/o timeout',
            'timed out', 'request timeout', 'connection refused', 'connection reset by peer', 'connection closed',
            'could not resolve host', 'dial tcp 1.2.3.4:443', 'error sending request for url', 'failed to lookup address',
            'network is unreachable', 'offline', 'OFFLINE mode', 'status = Unavailable', '502 Bad Gateway',
            '503 service unavailable', '504 gateway timeout', 'dns', 'DNS failure', 'tls', 'TLS handshake', 'mtls',
            'tlsx', 'dnsmasq', 'no such host', 'no route to host', 'proxyconnect tcp', 'unexpected EOF',
            'timed out and unauthorized', 'connection refused then timed out', 'Σ offline', 'é not logged in',
            'x' * 300 + ' not logged in', 'status:\n401', 'status=401', 'code 401', 'HTTP\t401', 'h t t p 401',
            'status code:401', 'xstatus 401', 'status xcode 401', '(status 401)']


def _sanitize_corpus():
    texts = ['Hello', ' Hello', 'Hello ', 'a  b', 'a\tb', 'a\nb', 'a\r\nb', '\x1b[31mRed\x1b[0m', '\x1b]0;title\x07x',
             '\x1b]0;title\x1b\\x', '\x1b]0;unterminated', '\x1b[', '\x1b[31', '\x1bX', 'Bidi\u202eTest\u2066x',
             '\u200e\u200f\u061c', 'e\u0301 combining', '\u0600 prepend', 'zwj\u200d x', '\u2028line', 'x\u0085y',
             '名字很长的限额组名称超过二十四个字符的情况测试一下好吗', '\U0001F468\u200d\U0001F469\u200d\U0001F467 family',
             'a \u0301b', ' \u0301', 'a\u200eb', '\x1b]0;a\x1b[31mb\x07c', 'x\x7fy', 'x\x80y', '\u3000full width space',
             'Very long name that exceeds twenty-four characters', 'abcdefghijklmnop', 'abcdefghijklmnopq', '', '   ',
             'a' * 16 + ' ', 'é' * 20, 'tab\tand\nnewline', 'x\u0007bell', '\U0001F1FA\U0001F1F8\U0001F1E8\U0001F1F3']
    return [[str(limit), text] for limit in (16, 24, 1, 0) for text in texts]


def _lang_corpus():
    rows = [
        ('en', None, None, None, None, None), ('zh', None, None, None, None, None), ('zh-CN', None, None, None, None, None),
        ('pt-BR', None, None, None, None, None), ('', None, None, None, 'zh_CN.UTF-8', None), ('auto', None, None, None, None, 'zh-Hans'),
        ('AUTO', None, None, None, None, 'en'), ('und', None, None, None, 'zh', None), ('utf', None, None, None, None, 'zh'),
        (None, 'zh_TW.UTF-8', None, None, 'en_US.UTF-8', None), (None, None, 'zh', None, None, None), (None, None, None, 'zh:en', None, None),
        (None, None, None, 'und', 'zh_CN', None), (None, None, None, None, ' zh ', None), (None, None, None, None, 'yue-HK', None),
        (None, None, None, None, 'cmn', None), (None, None, None, None, 'zho', None), (None, '', None, None, 'zh', None),
        (None, None, None, None, '\u212ao', None), (None, None, None, None, 'ZH-hk', None), (None, None, None, None, 'C', 'zh'),
        (None, None, None, None, 'C.UTF-8', 'zh'), (None, None, None, None, 'POSIX', 'zh-Hant-TW'), (None, None, None, None, None, 'zh-Hans-CN'),
        (None, None, None, None, None, None), (None, None, None, None, '\u3000zh', None), (None, None, None, None, '\u00a0zh', None),
        (None, None, None, None, '\nzh', None), (None, None, None, None, 'zh@calendar', None), (None, None, None, None, 'zhx', None),
        (None, None, None, None, 'zhxy', 'zh'), (None, None, None, None, 'z', 'zh'), (None, None, None, None, 'UTF-8', 'zh'),
        (None, None, None, None, 'ja_JP', 'zh'), ('x', None, None, None, None, None), ('toolong', None, None, None, None, None),
        ('e1', None, None, None, None, None), ('en-', None, None, None, None, None), ('en-123456789', None, None, None, None, None),
        ('zh-Hans-CN', None, None, None, None, None), ('ｚｈ', None, None, None, None, None), ('zh\u00a0', None, None, None, None, None),
        ('en_us', None, None, None, None, None), ('autox', None, None, None, None, None), ('aut', None, None, None, None, None),
        ('zh--CN', None, None, None, None, None), ('zh-', None, None, None, None, None), ('zh_TW_x', None, None, None, None, None),
        ('-zh', None, None, None, None, None), ('zh-12345678', None, None, None, None, None), ('abcd', None, None, None, None, None),
    ]
    return [list(row) for row in rows]


def _titles_corpus():
    return [['Same', 'Same', 'Same (1)'], ['A' * 24, 'A' * 24], ['A' * 22 + ' B', 'A' * 22 + ' B'], ['é', 'e\u0301'],
            ['x', 'y'], ['Same'], ['Same', 'same'], ['名' * 24, '名' * 24], ['a \u00a0b' * 5, 'a \u00a0b' * 5],
            ['Same', 'Same', 'Same', 'Same (2)', 'Same (1)'], ['(1)', '(1)'], ['Gemini 3 Pro Previe Alpha'] * 2,
            ['👨\u200d👩\u200d👧' * 10] * 2, ['k', 'k (1)', 'k', 'k (1)']]


def _codex_corpus():
    good = '"rateLimits":{"primary":{"usedPercent":10,"windowDurationMins":300}}'
    lines = ['{"jsonrpc":"2.0","id":1,"result":{}}', '{"id":1.0,"result":{}}', '{"id":"1","result":{}}',
             '{"id":1,"method":"x","result":{}}', '{"id":1,"method":null}', '{"id":3,"result":{}}', '[]', 'null', '',
             '{"id":2,"result":{%s}}' % good, '{"id":2e0,"result":{%s}}' % good, '{"id":2,"result":null}',
             '{"id":2,"result":[]}', '{"id":2,"result":{}}', '{"id":2,"error":{"code":-32000,"message":"Unauthorized"}}',
             '{"id":1,"error":{"code":-32601}}', '{"id":2,"error":{"code":"E1"}}', '{"id":2,"error":{"code":1.5}}',
             '{"id":2,"error":{"code":1e3}}', '{"id":2,"error":{}}', '{"id":2,"error":"bad"}', '{"id":2,"error":null,"result":{%s}}' % good,
             '{"id":2,"result":{"rateLimitsByLimitId":{"b":{"primary":{"usedPercent":1}},"codex":{"primary":{"usedPercent":2}},'
             '"a":{"limitName":" Pro ","secondary":{"usedPercent":3,"windowDurationMins":1440,"resetsAt":1800003600}}}}}',
             '{"id":2,"result":{"rateLimitsByLimitId":{"\u00e9":{"primary":{"usedPercent":1}},"z":{"primary":{"usedPercent":1}},'
             '"E":{"primary":{"usedPercent":1}},"\U0001F642":{"primary":{"usedPercent":1}},"e\u0301x":{"primary":{"usedPercent":1}}}}}',
             '{"id":2,"result":{"rateLimits":{"limitId":"x","primary":{"usedPercent":150,"resetsAt":"soon"},'
             '"secondary":{"usedPercent":-5,"windowDurationMins":4320,"resetsAt":86400}}}}',
             '{"id":2,"result":{"rateLimits":{"primary":{"usedPercent":5,"windowDurationMins":9223372036854775808}}}}',
             '{"id":2,"result":{"rateLimits":{"primary":{"usedPercent":5,"windowDurationMins":3e2}}}}',
             '{"id":2,"result":{"rateLimits":{"primary":{"usedPercent":true}}}}',
             '{"id":2,"result":{"rateLimitsByLimitId":{},"rateLimits":{"primary":{"usedPercent":5}}}}',
             '{"id":2,"result":{"rateLimitsByLimitId":{"a":{}},"rateLimits":{"primary":{"usedPercent":5}}}}']
    return [[line] for line in lines]


def _usage(result, **extra):
    value = {'type': 'result', 'subtype': 'success', 'is_error': False, 'num_turns': 0, 'result': result,
             'total_cost_usd': 0}
    value.update(extra)
    return json.dumps(value, ensure_ascii=False)


USAGE_TEXT = ('Current session: 3% used · 8m of 5h · resets Dec 15 at 12am (America/Los_Angeles)\n'
              'Current week (all models): 17% used · day 5 of 7 · resets Dec 16 at 8pm (America/Los_Angeles)\n'
              'Current week (Sonnet only): 0% used • 第 5 天 / 共 7 天 | resets Dec 16 at 8pm (America/Los_Angeles) · extra\n')
MODERN_TEXT = ('Current session: 23% used\nResets 3pm (America/Los_Angeles)\n\nCurrent week (all models): 41.5% used · '
               'Resets Jan 20, 9am (America/Los_Angeles)\nCurrent week (Opus): 100% used - resets Jan 20 at 9:30am (Europe/Paris)\n'
               "You're now using your overages.\n")


def _claude_corpus():
    now = str(NOW)
    rows = []

    def add(stdout, stderr=b'', exit_code=0, truncated=0, when=now):
        rows.append([str(exit_code), when, str(truncated), stdout, stderr])

    add(_usage(USAGE_TEXT))
    add(_usage(MODERN_TEXT))
    add(_usage(USAGE_TEXT), when='1765768080')  # 2025-12-14 19:08 PST: the Swift unit test's moment
    add(_usage(USAGE_TEXT, num_turns=1))
    add(_usage(USAGE_TEXT, num_turns='2'))
    add(_usage(USAGE_TEXT, num_turns=' 0x1p0 '))
    add(_usage(USAGE_TEXT, num_turns='inf'))
    add(_usage(USAGE_TEXT, num_turns='nan'))
    add(_usage(USAGE_TEXT, num_turns='1_0'))
    add(_usage(USAGE_TEXT, num_turns='\n1'))
    add(_usage(USAGE_TEXT, total_cost_usd=0.01))
    add(_usage(USAGE_TEXT, local_command='usage'))
    add(_usage(USAGE_TEXT, local_command='other'))
    add(_usage(USAGE_TEXT, is_error=True), exit_code=1)
    add(_usage(USAGE_TEXT), exit_code=1)
    add(_usage('Not logged in · Please run /login'))
    add(_usage('Not logged in. Token expired.'))
    add(_usage('Usage is temporarily unavailable.'))
    add(_usage('Request timed out'))
    add(_usage('Something odd: 5% used but no window'))
    add(_usage(''))
    add(_usage(USAGE_TEXT, credential_expires_at='2027-01-15T07:00:00Z'))
    add(_usage(USAGE_TEXT, credential_expires_at='2027-01-16T07:00:00Z'))
    add(_usage('nothing here', credential_expires_at='2027-01-16T07:00:00Z'))
    add(_usage('nothing here', credential_expires_at='soon'))
    add('noise\n' + _usage(USAGE_TEXT) + '\ntrailer')
    add('[' + _usage('x') + ',' + _usage(USAGE_TEXT) + ']')
    add('[' + _usage(USAGE_TEXT, num_turns=1) + ',' + _usage(USAGE_TEXT) + ']')
    add(_usage(USAGE_TEXT).encode() + b'\n\xff\xfe\n' + b'{"num_turns":1,"result":"hi"}')
    add(b'{"num_turns":1,"result":"hi"}\n\xff\xfe\n')
    add('\ufeff' + _usage(USAGE_TEXT))
    add('prefix ' + _usage(USAGE_TEXT) + ' suffix {"other":1}')
    add('', b'Error: not logged in\n', 1)
    add('', b'x' * 100 + b' token revoked', 1, 1)
    add('', b'unauthorized' + b'y' * 50, 1, 1)
    add('plain failure text', b'', 1)
    add('{"result":"  dial tcp: no such host  "}', b'', 1)
    add('{"result":5}')
    add('{"is_error":false}')
    add('{"is_error":true}', b'', 0)
    add(_usage('Current session: 23 % USED\nCurrent week: 9.25% used (resets in a bit)'))
    return rows


CLAUDE_TEXTS = [
    USAGE_TEXT, MODERN_TEXT, 'Current session: 3% used', 'Current session : 3% used', 'Current session:3%used',
    'Current session: 3%usedx', 'Current session: 1000% used', 'Current session: 99.99% used', 'Current session: 9.12345% used',
    'Current session: .5% used', 'Current session: 5.% used', 'Current session: 50 %  used', 'Current session: 50% Used!',
    'Current session: 50% used\nCurrent session: 10% used', 'Week: 10% used\nCurrent week: 20% used',
    'Current week (Experimental Model A): 10% used\nCurrent week (Experimental Model B): 20% used',
    'Current week (Opus 4): 10% used\nCurrent week (Sonnet 4.5): 20% used\nCurrent week (Haiku): 5% used\nCurrent week (haiku): 6% used',
    'Current week (): 10% used', 'Current week ( ): 10% used', 'Current week (\u2028): 10% used', 'Current week (ΣΑΣ): 1% used\nCurrent week (σας): 2% used',
    'Current week (e\u0301): 1% used\nCurrent week (\u00e9): 2% used', 'Current week )(: 1% used', 'Current week (a)(b): 1% used',
    'Current month: 10% used', 'Monthly: 10% used', ':10% used', 'x' * 81 + ': 10% used week', 'week' + 'é' * 80 + ': 10% used',
    'week' + 'é' * 77 + ': 10% used', 'Current session: 3% used\nWhat\'s contributing to your usage\nCurrent week: 9% used',
    "You're using your overages", 'You\u2019re currently using your overages!', 'you are now using your overages.',
    "You're now using your overages soon", 'Current session: 3% used\u00a0· resets\u202f3pm (UTC)',
    'Current session: 3% used · resets 3pm', 'Current session: 3% used · resets 3:30pm (UTC)',
    'Current session: 3% used · resets 3:30 pm (UTC)', 'Current session: 3% used · resets 3:30 p.m. (UTC)',
    'Current session: 3% used · resets 12am (UTC)', 'Current session: 3% used · resets 12pm (UTC)',
    'Current session: 3% used · resets 13pm (UTC)', 'Current session: 3% used · resets 0am (UTC)',
    'Current session: 3% used · resets 3:60pm (UTC)', 'Current session: 3% used · resets 03:05pm (UTC)',
    'Current session: 3% used · resets 003pm (UTC)', 'Current session: 3% used · resets 3:5pm (UTC)',
    'Current session: 3% used · resets Jan 16, 3pm (UTC)', 'Current session: 3% used · resets Jan 16 at 3pm (UTC)',
    'Current session: 3% used · resets January 16 3pm (UTC)', 'Current session: 3% used · resets Jan. 16 3pm (UTC)',
    'Current session: 3% used · resets Sept 16 3pm (UTC)', 'Current session: 3% used · resets Feb 30 3pm (UTC)',
    'Current session: 3% used · resets Jan 16 2027 3pm (UTC)', 'Current session: 3% used · resets Jan 16 2030 3pm (UTC)',
    'Current session: 3% used · resets Mar 14 2027 2:30am (America/Los_Angeles)',
    'Current session: 3% used · resets Nov 7 2027 1:30am (America/Los_Angeles)',
    'Current session: 3% used · resets Dec 25 3pm (UTC)', 'Current session: 3% used · resets Jan 1 3pm (UTC)',
    'Current session: 3% used · resets 3pm (Mars/Olympus_Mons)', 'Current session: 3% used · resets 3pm (PDT)',
    'Current session: 3% used · resets 3pm (BST)', 'Current session: 3% used · resets 3pm (GMT+8)',
    'Current session: 3% used · resets 3pm ()', 'Current session: 3% used · resets 3pm (UTC',
    'Current session: 3% used · resets 3pm (a(b)', 'Current session: 3% used · resets 7am (UTC)',
    'Current session: 3% used | presets 10pm (UTC)', 'Current session: 3% used - resets  - 3pm (UTC)',
    'Current session: 3% used · resets garbage', 'Current session: 3% used–resets 3pm (UTC)',
    'Current session: 3% used · Resets 3pm (UTC) | later', 'Current session: 3% used · resets\t3pm (UTC)',
    'Current session: 3% used · resetsX 3pm (UTC)', 'Current session: 3% used · resets 3 pm(UTC)',
    'Current session: 3% used · resets Jan 16 at 3pm', 'Current session: 3% used · resets 99999999999999999999pm',
    '\r\n\r\nCurrent session: 3% used\r\n', 'Current session: 3% used' + ' ' * 2000, 'x' * 1537 + '\nCurrent session: 3% used',
]


RESETS = ['3pm', '3pm (UTC)', '3:30pm (America/Los_Angeles)', 'Jan 16, 3pm (Asia/Shanghai)', 'Jan 16 2027 at 3pm (Europe/Paris)',
          'Dec 31 11:59pm (Pacific/Kiritimati)', 'Jan 1 12am (Etc/GMT+12)', 'Mar 14 2:30am (America/Los_Angeles)',
          'Mar 14 3:30am (America/Los_Angeles)', 'Nov 7 1:30am (America/Los_Angeles)', 'Mar 28 2:30am (Europe/London)',
          'Oct 31 1:30am (Europe/London)', 'Apr 4 2:30am (Australia/Lord_Howe)', 'Oct 3 2am (Australia/Lord_Howe)',
          '2am (America/Los_Angeles)', '1:30am (America/Los_Angeles)', 'Jan 16 2100 3pm (UTC)', 'Jan 16 1969 3pm (UTC)',
          'Jan 16 0001 3pm (UTC)', 'Jan 16 10000 3pm (UTC)', 'Feb 29 3pm (UTC)', 'Feb 29 2028 3pm (UTC)', 'Jan 0 3pm (UTC)',
          'jan 16 3PM (UTC)', 'JANUARY 16 3P.M. (UTC)', 'Jan 16 3 pm. (UTC)', '3pm (EST)', '3pm (Factory)', '3pm (UTC+05:30)',
          '3pm (Asia/Tehran)', '11pm (Asia/Kolkata)', 'Jan 16, 3pm  (UTC)', ' Jan 16 3pm (UTC) ', 'Jan 16  ,  3pm (UTC)',
          'Jan 16 at 3pm (UTC)', 'Jan 16 xat 3pm (UTC)', 'Jan,16,3pm (UTC)', 'Jan 16 2027 extra 3pm (UTC)', '16 Jan 3pm (UTC)',
          'Jan 2027 3pm (UTC)', '3pm\n(UTC)', '3pm (Africa/Casablanca)', 'Apr 15 3pm (Africa/Casablanca)']


def _reset_corpus():
    return [[text, str(now)] for now in (NOW, SUMMER, NEAR_DST, 1_775_000_000.0) for text in RESETS]


def _agy_payload(groups, status='success'):
    return json.dumps({'status': status, 'command': {'data': {'groups': groups}}}, ensure_ascii=False)


def _agy_corpus():
    bucket = {'id': 'b1', 'remaining_fraction': 0.4, 'window': '5h', 'reset_time': '2027-01-15T12:00:00Z'}
    gemini = {'name': 'Gemini 3 Pro', 'buckets': [bucket, {'id': 'b2', 'remaining_fraction': 1, 'window': 'weekly'},
                                                   {'id': 'b3', 'remaining_fraction': 0.9, 'window': 'daily', 'reset_time': ''}]}
    odd = {'name': 'gemini flash', 'buckets': [
        {'id': 'x1', 'remaining_fraction': 2, 'window': '90m'}, {'id': 'x2', 'remaining_fraction': -1, 'window': '2d'},
        {'id': 'x3', 'remaining_fraction': 0.5, 'window': 'monthly', 'name': 'Monthly cap'},
        {'id': 'x4', 'remaining_fraction': 0.5}, {'id': 'x5', 'remaining_fraction': 0.5, 'window': '0h'},
        {'id': 'x6', 'remaining_fraction': '0.5'}, {'remaining_fraction': 0.5}, {'id': 'x7', 'remaining_fraction': 0.25,
                                                                                  'window': ' 24H ', 'reset_time': 'soon'},
        {'id': 'x8', 'remaining_fraction': 0.25, 'window': '7d', 'reset_time': '2027-01-20T00:00:00+08:00'},
        {'id': 'x9', 'remaining_fraction': 0.25, 'window': '1d'}, {'id': 'y', 'remaining_fraction': 0.1, 'window': 'h'}]}
    texts = [
        _agy_payload([gemini]), _agy_payload([odd]), _agy_payload([gemini, {'name': 'Claude via Gemini', 'buckets': [bucket]},
                                                                   {'name': 'GPT Gemini', 'buckets': [bucket]},
                                                                   {'name': 'Other', 'buckets': [bucket]}]),
        _agy_payload([{'name': 'Gemini', 'buckets': []}]), _agy_payload([]), _agy_payload([gemini], status=' SUCCESS '),
        _agy_payload([gemini], status='error'), _agy_payload([gemini], status=''),
        json.dumps({'status': 'error', 'message': 'Unauthorized'}), json.dumps({'status': 'failed', 'error': 'dial tcp: no such host'}),
        json.dumps({'status': 'failed', 'response': 'timed out'}), json.dumps({'status': 'failed'}),
        'log line\n' + _agy_payload([gemini]) + '\n', 'log {"x":1}\n' + _agy_payload([gemini]) + ' trailing text',
        _agy_payload([gemini]) + '\n{"status":"error","message":"later"}', '{"a":{"b":1}} {"status":"success"}',
        'not json', '', '   ', '{"command":{"data":{"groups":"x"}}}', '[' + _agy_payload([gemini]) + ']',
        '{"status":"success","command":{"data":{"groups":[' + ','.join(json.dumps(
            {'name': f'Gemini {i}', 'buckets': [bucket]}) for i in range(20)) + ']}}}',
        '{"status":"success","command":{"data":{"groups":[{"name":"Gemini","buckets":[' + ','.join(json.dumps(
            {'id': f'b{i}', 'remaining_fraction': i / 10, 'window': f'{i + 1}h'}) for i in range(10)) + ']}]}}}',
        'garbage {"status": "success", "command": {"data": {"groups": [{"name":"Gemini","buckets":[{"id":"a","remaining_fraction":0.5}]}]}} {',
        '{"message":"x"' + '{' * 50, 'x}' * 30, '{"status":"success","command":{"data":{"groups":[]}}}\n{',
    ]
    return [[text] for text in texts]


def _agy_detail_corpus():
    noise = 'I1206 starting agent component\n' * 10
    texts = ['short', '  short  ', noise + 'dial tcp: lookup example.invalid: no such host\nError: exit status 1\nRun \'agy usage --help\'',
             noise + 'Error: request failed\nE1206 login required for this account\nError: exit status 1',
             noise + 'fatal: something\nmore', noise + 'F1234 crash here\nx', noise + 'E123 short code\nx', noise + 'usage: agy\n',
             noise, 'x' * 300, '中' * 200, noise + 'timed out\nnot logged in\noffline', noise + 'offline\ntimed out',
             noise + 'failed to start\nError: x', '\n' * 300 + 'y', noise + '  \t  \n\r\n']
    return [[text] for text in texts]


def _agy_extract_corpus():
    texts = ['{"status":"x"}', 'a {"status":"x"} b', '{"a":1}', '{"status":"x"}\n{"other":1}', '{"message":"m"} {"a":{"status":"s"}}',
             '{"error":"e"', '{"x":"{\\"status\\":1}"}', '{"status":"a"}{"status":"b"}', 'x' * 100 + '{"status":"z"}' + '}' * 20]
    return [[text] for text in texts]


def _proxy_corpus():
    base = {'HTTPSEnable': 1, 'HTTPSProxy': 'proxy.example.com', 'HTTPSPort': 8443}
    cases = [base, dict(base, HTTPEnable=True, HTTPProxy='10.0.0.1', HTTPPort=8080), dict(base, HTTPSPort=True),
             dict(base, HTTPSPort=0), dict(base, HTTPSPort=65536), dict(base, HTTPSPort=8080.9), dict(base, HTTPSEnable=0),
             dict(base, HTTPSEnable='1'), dict(base, HTTPSProxy=' host '), dict(base, HTTPSProxy='-bad.com'),
             dict(base, HTTPSProxy='bad-.com'), dict(base, HTTPSProxy='a..b'), dict(base, HTTPSProxy='a.b.'),
             dict(base, HTTPSProxy='a' * 64 + '.com'), dict(base, HTTPSProxy='a' * 63 + '.com'), dict(base, HTTPSProxy='::1'),
             dict(base, HTTPSProxy='fe80::1%en0'), dict(base, HTTPSProxy='[::1]'), dict(base, HTTPSProxy='user@host'),
             dict(base, HTTPSProxy='hôst'), dict(base, HTTPSProxy=''), dict(base, HTTPSProxy=5),
             dict(base, ExceptionsList=['*.local', '169.254/16', ' spaced ', 'bad host', 'localhost', '*.', '*', 'a' * 254, 'ok:80']),
             dict(base, ExceptionsList=['x', 5]), dict(base, ExceptionsList='x'), dict(base, ExceptionsList=[f'h{i}' for i in range(70)]),
             {'HTTPEnable': 1, 'HTTPProxy': '2001:db8::1', 'HTTPPort': 3128}, {}]
    return [[json.dumps(case)] for case in cases]


def corpora():
    return {
        'json': _json_corpus(), 'escape': _escape_corpus(), 'iso': _iso_corpus(), 'classify': [[t] for t in CLASSIFY],
        'sanitize': _sanitize_corpus(), 'lang': _lang_corpus(), 'titles': _titles_corpus(), 'codex': _codex_corpus(),
        'claude': _claude_corpus(), 'claude-text': [[t, str(n)] for n in (NOW, NEAR_DST) for t in CLAUDE_TEXTS],
        'reset': _reset_corpus(), 'agy': _agy_corpus(), 'agy-detail': _agy_detail_corpus(),
        'agy-extract': _agy_extract_corpus(), 'proxy': _proxy_corpus(),
    }


def encode(item):
    """One corpus line: "x" + hex per field, "-" for None."""
    fields = []
    for value in item:
        if value is None:
            fields.append('-')
        else:
            fields.append('x' + (value.encode('utf-8', 'surrogatepass') if isinstance(value, str) else value).hex())
    return ' '.join(fields)
