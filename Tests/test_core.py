"""Unit tests for the program's core and its chat layout (formerly Tests/AgentQuotaTests.swift, ported in 3.0).

LayoutTests measure rows with Core Text in the fonts chat clients use, so column drift is caught in pixels.
"""
import ctypes
import math
from pathlib import Path
import re
import sys
import time
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agent_quota import constants, models  # noqa: E402
from agent_quota.models import QuotaGroup, QuotaWindow, Scheduled, classify_failure, parse_iso8601  # noqa: E402
from agent_quota.providers import antigravity, claude_code, codex  # noqa: E402
from agent_quota.report import group_titles, is_language_preference, quota_heading, render, use_english  # noqa: E402
from agent_quota.text import sanitize_text  # noqa: E402


def kind(call):
    try:
        call()
    except models.ProviderError as error:
        return error.kind
    return None


@unittest.skipUnless(sys.platform == 'darwin', 'ICU and CoreFoundation')
class CoreTests(unittest.TestCase):
    def test_identity_and_budgets(self):
        self.assertEqual(models.CLAUDE_DIRECTORY, 'com.koolee.agent-quota.claude-cli')
        self.assertEqual(constants.AGY_SECONDS, 22)

    def test_claude_usage_progress_fields_and_zones(self):
        now = parse_iso8601('2026-12-14T19:08:00-08:00')
        midnight, weekly = parse_iso8601('2026-12-15T00:00:00-08:00'), parse_iso8601('2026-12-16T20:00:00-08:00')
        text = ('Current session: 3% used · 8m of 5h · resets Dec 15 at 12am (America/Los_Angeles)\n'
                'Current week (all models): 17% used · day 5 of 7 · resets Dec 16 at 8pm (America/Los_Angeles)\n'
                'Current week (Sonnet only): 0% used • 第 5 天 / 共 7 天 | resets Dec 16 at 8pm (America/Los_Angeles) · extra')
        rows, _ = claude_code.parse_usage_text(text, now)
        self.assertEqual([w.remaining_percent for w in rows], [97, 83, 100])
        self.assertEqual([w.reset_state.epoch for w in rows], [midnight, weekly, weekly])

        def parse(suffix):
            windows, _ = claude_code.parse_usage_text('Current session: 3% used' + suffix, now)
            return windows[0].reset_state
        for prefix in (' ', ' · ', ' - ', ' · 1h 8m of 5h · ', ' • 8m of 5h | '):
            self.assertEqual(parse(prefix + 'resets Dec 15 at 12am (America/Los_Angeles)').epoch, midnight, prefix)
        self.assertEqual(parse(' · 8m of 5h · resets Dec 15 at 3am (America/Port-au-Prince)').epoch, midnight)
        for suffix in (' · 8m of 5h', ' · presets 10pm (UTC)', ' · 8m of 5h · resets garbage', ' · 8m of 5h\nresets 10pm (UTC)'):
            self.assertEqual(parse(suffix), models.UNKNOWN, suffix)

    def test_review_fixes(self):
        self.assertEqual(kind(lambda: antigravity.parse_usage_output('{"status":"error","message":"Unauthorized"}')),
                         models.AUTH_REQUIRED)
        noise = 'I1206 starting agent component\n' * 10
        verbose = noise + "dial tcp: lookup example.invalid: no such host\nError: exit status 1\nRun 'agy usage --help'"
        self.assertTrue(antigravity.extract_meaningful_error_detail(verbose).startswith('dial tcp'))
        logged_out = noise + 'Error: request failed\nE1206 login required for this account\nError: exit status 1'
        self.assertEqual(classify_failure(antigravity.extract_meaningful_error_detail(logged_out)).kind, models.AUTH_REQUIRED)
        self.assertEqual(classify_failure('tls handshake failed').kind, models.NETWORK_FAILURE)
        self.assertEqual(classify_failure('outlasts dnsmasq').kind, models.PROCESS_FAILED)
        self.assertIsNone(claude_code.parse_reset_text('Dec 15 at 12am (Mars/Olympus_Mons)'))
        self.assertIsNotNone(claude_code.parse_reset_text('Dec 15 at 12am (UTC)'))
        self.assertEqual(kind(lambda: claude_code.parse_usage_command_output(b'{"result":"Not logged in. Token expired."}', b'', 0)),
                         models.AUTH_REQUIRED)
        self.assertEqual(kind(lambda: claude_code.parse_usage_command_output(b'{"result":"Usage is temporarily unavailable."}', b'', 0)),
                         models.NETWORK_FAILURE)
        # Invalid UTF-8 on one line must not hide a model-call marker on another.
        with self.assertRaises(claude_code.ModelCallDetected):
            claude_code.parse_usage_command_output(b'{"num_turns":1,"result":"hi"}\n\xff\xfe\n', b'', 0)
        scopes, _ = claude_code.parse_usage_text('Current week (Experimental Model A): 10% used\n'
                                                 'Current week (Experimental Model B): 20% used')
        self.assertEqual(len(scopes), 2)
        self.assertTrue(all(len(w.caption) <= 16 for w in scopes))
        # Codex: an entry without windows never takes one of the 16 group slots.
        by_id = {'limit-00': (None, None, None, None)}
        by_id.update({f'limit-{i:02d}': (None, None, (10.0, None, None), None) for i in range(1, 17)})
        self.assertEqual(len(codex.parse_rate_limits_result(None, by_id).groups), 16)
        window = QuotaWindow(('days', 1), 1, models.UNTOUCHED)
        same = QuotaGroup('Gemini 3 Pro Previe Alpha', [window])
        self.assertTrue(all('  ' not in t for t in group_titles([same, same])))

    def test_basics(self):
        failure = classify_failure('connection refused secret-123')
        self.assertEqual(failure.kind, models.NETWORK_FAILURE)
        self.assertNotIn('secret-123', repr(failure) + str(failure))
        self.assertEqual(sanitize_text('\x1b[31mHello\x1b[0m\n\u202eworld', 16), 'Hello world')
        self.assertEqual(models.clamp_fraction(math.nan), 0)
        self.assertFalse(models.is_valid_epoch(math.inf))

    def test_period_labels(self):
        for minutes, expected in [(1440, '𝟷𝚍'), (20160, '𝟷𝟺𝚍'), (45, '𝟺𝟻𝚖'), (720, '𝟷𝟸𝚑'), (290, '𝟻𝚑'), (310, '𝟻𝚑'),
                                  (311, '𝟹𝟷𝟷𝚖'), (1400, '𝟷𝚍'), (10200, '𝟽𝚍')]:
            window = QuotaWindow(codex.period(minutes, models.UNKNOWN_PERIOD), 0.5, models.UNKNOWN)
            for terminal in (True, False):
                row = render(window, terminal=terminal)
                self.assertTrue(row.startswith(expected + (' ' if terminal else '')), row)
        self.assertEqual(codex.period(None, ('hours', 5)), ('hours', 5))
        self.assertEqual(codex.period(0, ('days', 7)), ('days', 7))
        scoped = claude_code.parse_usage_text('Current week (Sonnet only): 2% used')[0][0]
        self.assertTrue(render(scoped).startswith('Sonnet\n𝟽𝚍'))

    def test_languages(self):
        self.assertFalse(use_english('zh-Hans', {'LANG': 'en_US.UTF-8'}, ['en']))
        self.assertTrue(use_english('en', {'LANG': 'zh_CN'}, ['zh']))
        self.assertFalse(use_english(None, {'LC_MESSAGES': 'zh_TW.UTF-8', 'LANG': 'en'}, []))
        self.assertTrue(use_english(None, {'LC_ALL': 'en_US', 'LC_MESSAGES': 'zh_CN'}, []))
        self.assertFalse(use_english('auto', {'LANG': 'C.UTF-8'}, ['zh-Hans-CN']))
        self.assertTrue(use_english(None, {}, []))
        self.assertTrue(use_english(None, {}, ['fr-FR', 'zh']))
        self.assertFalse(use_english(' zh ', {'LANG': 'en_US.UTF-8'}, ['en']))
        self.assertFalse(use_english('zh\u00a0', {'LANG': 'en_US.UTF-8'}, ['en']))
        self.assertFalse(use_english(None, {'LANG': ' \u3000zh\t '}, ['en']))
        self.assertTrue(use_english('\x1czh', {'LANG': 'en_US.UTF-8'}, ['en']))
        self.assertFalse(is_language_preference('zh\u00a0'))
        for accepted in ('', 'auto', 'AUTO', 'zh', 'en', 'zh-CN', 'zh_Hans_CN', 'pt-BR', 'yue'):
            self.assertTrue(is_language_preference(accepted), accepted)
        for refused in ('oops', '-v', '--mcp', 'z', 'zh-', 'zh CN', '../zh', 'zh-toolongsubtag'):
            self.assertFalse(is_language_preference(refused), refused)


def sample_rows(now):
    def window(n, weekly, state=None):
        return QuotaWindow(('days', 7) if weekly else ('hours', 5), n / 100,
                           state if state is not None else Scheduled(now + (183630 if weekly else 9270)))
    rows = [render(w, now=now) for n in range(101) for w in (window(n, False), window(n, True), window(n, False, models.UNKNOWN))]
    rows += [render(window(100, False, models.UNTOUCHED), now=now), render(window(0, True, Scheduled(now - 1)), now=now)]
    return window, rows


def normalized(text):
    return ' '.join(part for part in re.split(r'[\s\u2800]+', text) if part)


@unittest.skipUnless(sys.platform == 'darwin', 'ICU and CoreFoundation')
class RowTests(unittest.TestCase):
    def test_rows(self):
        now = time.time()
        window, rows = sample_rows(now)
        for n in range(101):
            for weekly in (False, True):
                line = render(window(n, weekly), terminal=True, now=now)
                self.assertEqual(line.index('%'), 15)
                self.assertEqual(line.index('·'), 17)
                self.assertTrue(all(not c.isspace() or c == ' ' for c in line))
        for english in (False, True):
            self.assertEqual(normalized(quota_heading(english)), 'Remaining Resets in' if english else '剩余额度 距重置')
        self.assertEqual(normalized(rows[0]), '𝟻𝚑 ⣀⣀⣀⣀⣀⣀⣀⣀ 𝟶% · 𝟶𝟸𝚑 𝟹𝟺𝚖')
        self.assertEqual(normalized(render(window(83, True, models.UNKNOWN), now=now)), '𝟽𝚍 ⣿⣿⣿⣿⣿⣿⣶⣀ 𝟾𝟹% · 𝚄𝚗𝚔𝚗𝚘𝚠𝚗')
        self.assertTrue(all('—' not in row and '% · ' in row for row in rows))
        # Rows are language-neutral: every reset state uses the monospace alphabet.
        self.assertTrue(render(window(100, True), now=now).endswith('𝟷𝟶𝟶% · 𝟶𝟸𝚍 𝟶𝟹𝚑'))
        self.assertTrue(render(window(100, False, models.UNTOUCHED), now=now).endswith('𝟷𝟶𝟶% · 𝙵𝚞𝚕𝚕'))
        self.assertTrue(render(window(30, False, models.UNKNOWN), now=now).endswith('𝟹𝟶% · 𝚄𝚗𝚔𝚗𝚘𝚠𝚗'))
        self.assertTrue(render(window(0, False, Scheduled(now + 35)), now=now).endswith('𝟶% · 𝟶𝟶𝚑 𝟶𝟷𝚖'))
        self.assertTrue(rows[-1].endswith('% · 𝙽𝚘𝚠'))


class _CoreText:
    """Just enough Core Text to measure where a string index lands on a line, in points."""

    def __init__(self):
        vp, lg = ctypes.c_void_p, ctypes.c_long
        cf = ctypes.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
        ct = ctypes.CDLL('/System/Library/Frameworks/CoreText.framework/CoreText')
        for fn, args, result in ((cf.CFStringCreateWithCharacters, [vp, ctypes.c_char_p, lg], vp),
                                 (cf.CFDictionaryCreate, [vp, ctypes.POINTER(vp), ctypes.POINTER(vp), lg, vp, vp], vp),
                                 (cf.CFAttributedStringCreate, [vp, vp, vp], vp), (cf.CFRelease, [vp], None),
                                 (cf.CFStringGetCString, [vp, ctypes.c_char_p, lg, ctypes.c_uint32], ctypes.c_bool),
                                 (ct.CTFontCreateWithName, [vp, ctypes.c_double, vp], vp),
                                 (ct.CTFontCreateUIFontForLanguage, [ctypes.c_uint32, ctypes.c_double, vp], vp),
                                 (ct.CTFontCopyPostScriptName, [vp], vp),
                                 (ct.CTLineCreateWithAttributedString, [vp], vp),
                                 (ct.CTLineGetOffsetForStringIndex, [vp, lg, ctypes.POINTER(ctypes.c_double)], ctypes.c_double)):
            fn.argtypes, fn.restype = args, result
        self.cf, self.ct = cf, ct
        self.key = vp.in_dll(ct, 'kCTFontAttributeName')
        self.key_callbacks = ctypes.addressof(ctypes.c_char.in_dll(cf, 'kCFTypeDictionaryKeyCallBacks'))
        self.value_callbacks = ctypes.addressof(ctypes.c_char.in_dll(cf, 'kCFTypeDictionaryValueCallBacks'))

    def string(self, text):
        data = text.encode('utf-16-le')
        return self.cf.CFStringCreateWithCharacters(None, data, len(data) // 2)

    def font(self, name, size=16.0):
        if name == 'system':
            return self.ct.CTFontCreateUIFontForLanguage(2, size, None)  # kCTFontUIFontSystem
        ref = self.string(name)
        try:
            return self.ct.CTFontCreateWithName(ref, size, None)
        finally:
            self.cf.CFRelease(ref)

    def postscript_name(self, font):
        name = self.ct.CTFontCopyPostScriptName(font)
        try:
            buffer = ctypes.create_string_buffer(256)
            return buffer.value.decode() if self.cf.CFStringGetCString(name, buffer, 256, 0x08000100) else ''
        finally:
            self.cf.CFRelease(name)

    def offset(self, font, text, index):
        """x of UTF-16 index `index` in `text` set in `font`."""
        string = self.string(text)
        keys, values = (ctypes.c_void_p * 1)(self.key.value), (ctypes.c_void_p * 1)(font)
        attributes = self.cf.CFDictionaryCreate(None, keys, values, 1, self.key_callbacks, self.value_callbacks)
        attributed = self.cf.CFAttributedStringCreate(None, string, attributes)
        line = self.ct.CTLineCreateWithAttributedString(attributed)
        try:
            return self.ct.CTLineGetOffsetForStringIndex(line, index, None)
        finally:
            for ref in (line, attributed, attributes, string):
                self.cf.CFRelease(ref)


# gateway/platforms/whatsapp_common.py in Hermes: _OUTBOUND_ODD_SPACE_RE, every Unicode space becomes ASCII.
_WHATSAPP = re.compile('[\u00a0\u1680\u180e\u2000-\u200a\u202f\u205f\u3000]')


def utf16(text):
    return len(text.encode('utf-16-le')) // 2


@unittest.skipUnless(sys.platform == 'darwin', 'Core Text')
class LayoutTests(unittest.TestCase):
    """Chat text in proportional fonts, in monospace card fonts (the Hermes apps' command card, where
    Chinese is one em wide, not two cells) and on WhatsApp; Menlo also stands in for a terminal."""

    def test_columns_line_up_in_chat_fonts(self):
        text = _CoreText()
        now = time.time()
        window, rows = sample_rows(now)
        # The system font, Helvetica Neue, Arial, the monospaced system font (SF Mono) and Menlo.
        fonts = ['system', 'HelveticaNeue', 'ArialMT', '.AppleSystemUIFontMonospaced-Regular', 'Menlo-Regular']
        cases = [(name, False, False) for name in fonts] + [('system', False, True), ('Menlo-Regular', True, False)]
        for name, terminal, whatsapp in cases:
            with self.subTest(font=name, terminal=terminal, whatsapp=whatsapp):
                font = text.font(name)
                self.assertTrue(font, name)
                # Core Text silently substitutes another font for an unknown name (the system font comes from its own API).
                if name != 'system':
                    self.assertEqual(text.postscript_name(font), name)
                try:
                    def x(row, column):
                        shown = _WHATSAPP.sub(' ', row) if whatsapp else row
                        return text.offset(font, shown, utf16(row[:column]))
                    samples = [render(window(n, False), terminal=True, now=now) for n in range(101)] if terminal else rows
                    times = [x(row, row.index('·') + 2) for row in samples]
                    bars = [x(row, 3) for row in samples]
                    for english in (False, True):
                        title = quota_heading(english, terminal=terminal)
                        start = len(title) - len('Resets in' if english else '距重置')
                        if terminal:
                            # A terminal gives a Chinese character two cells, unlike Core Text.
                            cells = sum(1 if c.isascii() else 2 for c in title[:start])
                            self.assertTrue(all(row.index('·') + 2 == cells for row in samples))
                        else:
                            # HTML collapses runs of ASCII spaces; chat spacing must not rely on them.
                            self.assertNotIn('  ', title)
                            self.assertTrue(all('  ' not in row for row in samples))
                            # Against the average row: one- and two-digit rows sit slightly right of 100% rows.
                            drift = abs(x(title, start) - sum(times) / len(times))
                            self.assertLess(drift, 5, f'header drift {drift:.2f}')
                    self.assertLess(max(bars) - min(bars), 0.1, 'gauge column drift')
                    self.assertLess(max(times) - min(times), 3, 'reset column drift')
                finally:
                    text.cf.CFRelease(font)


@unittest.skipUnless(sys.platform == 'darwin', 'ICU and CoreFoundation')
class EdgeCaseTests(unittest.TestCase):
    """Parser, timezone, proxy, and long-lived cache edge cases preserved as pure Python tests."""

    def test_jsonvalue_edge_cases_and_escaping(self):
        from agent_quota import jsonvalue as J
        for bad in (b'{"s":"x",}', b'{"a":[1,2,]}', b'{"i":01}', b'{"i":+1}', b'{"n":.5}', b'{"n":1.}',
                    b'{"n":1e400}', b'{"n":NaN}', b'{"n":Infinity}', b'{"s":"a\tb"}', b'{"s":"\\x"}',
                    b'{"s":"\\udc00"}', b'{"s":"\\ud83d"}', b'{"s":"\\ud83d\\u0041"}', b'\xef\xbb\xbf{"s":"x"}',
                    b'{"s":"x"} {}', b'', b'"a\\', b'[' * 65 + b']' * 65, b'[' * 2000 + b']' * 2000):
            self.assertIs(J.parse(bad), J.MISSING, bad)
        self.assertEqual(J.get(J.parse(b'{"s":"a","s":"b"}'), 's'), 'b')
        self.assertEqual(J.get(J.parse(b'{"s":"\\uD83D\\uDE00"}'), 's'), '\U0001F600')
        self.assertEqual(J.get(J.parse(b'{"s":"\xff"}'), 's'), '\ufffd')
        self.assertEqual(J.int64(J.parse(b'1e2')), 100)
        self.assertEqual(J.int64(J.parse(b'-0')), 0)
        self.assertIsNone(J.int64(J.parse(b'1.5')))
        self.assertEqual(J.escaped('a"b\\c\n\t\r\b\f\x00\x1f/'), b'"a\\"b\\\\c\\n\\t\\r\\b\\f\\u0000\\u001f/"')

    def test_iso8601_edge_cases(self):
        for valid in ('2026-12-15T08:00:00Z', '2026-12-15t08:00:00z', '2026-12-15 08:00:00Z',
                      '2026-12-15T08:00:00.123456789Z', '2026-12-15T08:00:00+08:00', '2026-12-15T08:00:00-0530',
                      '2026-12-15T08:00:00+23:59', '2024-02-29T00:00:00Z', '0001-01-01T00:00:00Z',
                      '9999-12-31T23:59:59Z', '  2026-12-15T08:00:00Z \n', '2026-12-15T08:00:00-00:00'):
            self.assertIsNotNone(parse_iso8601(valid), valid)
        for bad in ('2026-12-15T08:00:00.Z', '2026-12-15T08:00:00+08', '2026-12-15T08:00:00+24:00',
                    '2026-12-15T08:00:00+08:60', '2026-12-15T08:00:00', '2026-02-29T00:00:00Z',
                    '2026-13-01T00:00:00Z', '2026-12-15T24:00:00Z', '2026-12-15T23:59:60Z',
                    '0000-01-01T00:00:00Z', '2026-12-15T08:00:00ZZ', '２０２６-12-15T08:00:00Z', ''):
            self.assertIsNone(parse_iso8601(bad), bad)

    def test_classify_bytes_matrix(self):
        cases = [
            ('HTTP/1.1 401 Unauthorized', models.AUTH_REQUIRED),
            ('status code = 401', models.AUTH_REQUIRED),
            ('status:\n401', models.AUTH_REQUIRED),
            ('Please Sign In', models.AUTH_REQUIRED),
            ('timed out and unauthorized', models.AUTH_REQUIRED),
            ('unauthorized proxy 407', models.PROCESS_FAILED),
            ('authority expired', models.PROCESS_FAILED),
            ('status401', models.PROCESS_FAILED),
            ('design in', models.PROCESS_FAILED),
            ('mtls', models.PROCESS_FAILED),
            ('dnsmasq', models.PROCESS_FAILED),
            ('connection refused then timed out', models.TIMEOUT),
            ('502 Bad Gateway', models.NETWORK_FAILURE),
            ('Σ offline', models.NETWORK_FAILURE),
        ]
        for text, expected in cases:
            self.assertEqual(models.classify_bytes(text.encode('utf-8')), expected, text)

    def test_codex_claude_antigravity_and_proxy_edge_cases(self):
        from agent_quota.environment import system_proxy_environment
        from agent_quota.macos import Number
        # Codex: float IDs, error without message, empty rateLimitsByLimitId fallback, non-numeric usedPercent
        self.assertIs(codex.parse_jsonrpc_line(b'{"id":1.0,"result":{}}'), codex.INITIALIZE_OK)
        self.assertIsNone(codex.parse_jsonrpc_line(b'{"id":"1","result":{}}'))
        self.assertEqual(kind(lambda: codex.parse_jsonrpc_line(b'{"id":2,"error":{"code":-32601}}')), models.PROCESS_FAILED)
        snap = codex.parse_jsonrpc_line(b'{"id":2e0,"result":{"rateLimitsByLimitId":{},"rateLimits":{"primary":{"usedPercent":20}}}}')
        self.assertEqual(snap.groups[0].windows[0].remaining_percent, 80)
        self.assertEqual(kind(lambda: codex.parse_jsonrpc_line(b'{"id":2,"result":{"rateLimits":{"primary":{"usedPercent":true}}}}')), models.INVALID_RESPONSE)

        # Claude: string number parsing and diverse time zones / abbreviations
        self.assertEqual(claude_code._string_number(' 2.5 '), 2.5)
        self.assertTrue(math.isinf(claude_code._string_number('inf')))
        self.assertTrue(math.isnan(claude_code._string_number('nan')))
        for bad in ('', '1_0', '\n1', 'nan(\u212a)'):
            self.assertIsNone(claude_code._string_number(bad), repr(bad))
        now = 1_800_000_000.0
        for expr in ('3pm (UTC)', '3pm (EST)', '3pm (BST)', '3pm (Factory)', '3pm (GMT+8)',
                     '3pm (UTC+05:30)', '3pm (Asia/Tehran)', '11pm (Asia/Kolkata)',
                     'Dec 31 11:59pm (Pacific/Kiritimati)', 'Jan 16 at 3pm (Europe/Paris)'):
            self.assertIsNotNone(claude_code.parse_reset_text(expr, now), expr)
        for bad in ('3pm (Mars/Olympus_Mons)', '3pm ()', '3pm\n(UTC)', 'Feb 29 3pm (UTC)', 'Jan 16 10000 3pm (UTC)'):
            self.assertIsNone(claude_code.parse_reset_text(bad, now), bad)

        # Antigravity: padded status, response error field, unknown window fallback, noisy extraction
        ok = antigravity.parse_usage_output('{"status":" SUCCESS ","command":{"data":{"groups":[{"name":"Gemini","buckets":'
                                            '[{"id":"a","window":" 24H ","remaining_fraction":0.5},{"id":"b","window":"monthly","remaining_fraction":0.2}]}]}}}')
        self.assertEqual([w.period for w in ok.groups[0].windows], [('days', 1), models.UNKNOWN_PERIOD])
        self.assertEqual(ok.groups[0].windows[1].caption, 'monthly')
        self.assertEqual(kind(lambda: antigravity.parse_usage_output('{"status":"failed","response":"timed out"}')), models.TIMEOUT)
        self.assertEqual(antigravity.extract_last_json_object('{"status":"a"}{"status":"b"}'), '{"status":"b"}')

        # System proxy: IPv6 brackets, invalid hosts, exception cap and non-string rejection
        env = system_proxy_environment({'HTTPEnable': Number(True, 1, True), 'HTTPProxy': '2001:db8::1',
                                        'HTTPPort': Number(True, 3128), 'ExceptionsList': [f'h{i}' for i in range(70)]})
        self.assertEqual(env['HTTP_PROXY'], 'http://[2001:db8::1]:3128')
        self.assertEqual(len(env['NO_PROXY'].split(',')), 3 + 64)
        for bad_host in ('fe80::1%en0', '[::1]', 'user@host', 'a' * 64 + '.com', 'a..b'):
            self.assertEqual(system_proxy_environment({'HTTPSEnable': Number(True, 1), 'HTTPSProxy': bad_host, 'HTTPSPort': Number(True, 8443)}), {}, bad_host)
        bad_exc = system_proxy_environment({'HTTPSEnable': Number(True, 1), 'HTTPSProxy': 'proxy.example.com',
                                            'HTTPSPort': Number(True, 8443), 'ExceptionsList': ['x', 5]})
        self.assertEqual(bad_exc['NO_PROXY'], 'localhost,127.0.0.1,::1')

    def test_localtime_change_refreshes_tz_and_claude_reset(self):
        from unittest.mock import patch
        from agent_quota import tz as tzmod
        now = 1_800_000_000.0  # 2027-01-15 08:00 UTC
        old_state = (tzmod._current, tzmod._localtime_target, tzmod._tz_zone)
        try:
            tzmod._current = tzmod._localtime_target = None
            tzmod._tz_zone = None  # simulate unset TZ so /etc/localtime is authoritative
            claude_code._span_cache.pop(b'', None)
            with patch.object(tzmod.os, 'readlink', return_value='/var/db/timezone/zoneinfo/America/Los_Angeles'):
                la_zone = tzmod.current()
                la_reset = claude_code.parse_reset_text('11pm', now)
            self.assertEqual(la_zone.identifier, 'America/Los_Angeles')
            with patch.object(tzmod.os, 'readlink', return_value='/var/db/timezone/zoneinfo/Asia/Tokyo'):
                tokyo_zone = tzmod.current()
                tokyo_reset = claude_code.parse_reset_text('11pm', now)
            self.assertEqual(tokyo_zone.identifier, 'Asia/Tokyo')
            self.assertIsNotNone(la_reset)
            self.assertIsNotNone(tokyo_reset)
            self.assertNotEqual(la_reset, tokyo_reset)
            self.assertEqual(tokyo_reset, parse_iso8601('2027-01-15T23:00:00+09:00'))
            self.assertEqual(la_reset, parse_iso8601('2027-01-15T23:00:00-08:00'))
        finally:
            tzmod._current, tzmod._localtime_target, tzmod._tz_zone = old_state
            claude_code._span_cache.pop(b'', None)

    def test_trusted_tool_dirs_cache_refreshes_after_ttl(self):
        import tempfile
        from unittest.mock import patch
        from agent_quota import environment
        with tempfile.TemporaryDirectory(prefix='aq-ttl-') as td:
            new_bin = Path(td).resolve() / 'new-bin'
            clock = [100.0]
            saved = list(environment._trusted_cache)
            try:
                environment._trusted_cache[:] = [-1.0, None, ()]
                with patch.object(environment, 'FIXTURES', True), \
                        patch.object(environment, 'trusted_tool_paths', return_value=[str(new_bin)]), \
                        patch.object(environment.time, 'monotonic', side_effect=lambda: clock[0]):
                    env1 = environment.provider_environment(models.ANTIGRAVITY, [])
                    self.assertNotIn(str(new_bin), env1['PATH'].split(':'))
                    new_bin.mkdir(mode=0o700)
                    clock[0] = 120.0  # within TTL -> still cached
                    env2 = environment.provider_environment(models.ANTIGRAVITY, [])
                    self.assertNotIn(str(new_bin), env2['PATH'].split(':'))
                    clock[0] = 161.0  # past TTL -> refreshed and picks up new_bin
                    env3 = environment.provider_environment(models.ANTIGRAVITY, [])
                    self.assertIn(str(new_bin), env3['PATH'].split(':'))
            finally:
                environment._trusted_cache[:] = saved


if __name__ == '__main__':
    unittest.main()
