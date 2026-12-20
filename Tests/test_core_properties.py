"""Property tests for the program's core (formerly Tests/PropertyTests.swift, ported with the program in 3.0).

Every historically fixed bug becomes a randomized invariant with a fixed seed; set AGENT_QUOTA_PROP_SEED to
explore other inputs. Module numbers follow the original Swift suite.
"""
import json
import math
import os
from pathlib import Path
import random
import re
import sys
import tempfile
import threading
import unittest
import zlib

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agent_quota import environment, jsonvalue, models, process  # noqa: E402
from agent_quota.environment import safe_canonical_directory, system_proxy_environment  # noqa: E402
from agent_quota.macos import Number  # noqa: E402
from agent_quota.models import QuotaGroup, QuotaWindow, UNKNOWN_PERIOD, classify_bytes, classify_failure, parse_iso8601  # noqa: E402
from agent_quota.process import BoundedBuffer, TerminationGuard  # noqa: E402
from agent_quota.providers import antigravity, claude_code, codex  # noqa: E402
from agent_quota.report import group_titles, is_language_preference, period_label, quota_heading, render, use_english  # noqa: E402
from agent_quota.text import grapheme_count, sanitize_text  # noqa: E402

SEED = int(os.environ.get('AGENT_QUOTA_PROP_SEED', '0xA6E4707A20261218'), 0)


def word(r, low, high):
    return ''.join(r.choice('abcdefghijklmnopqrstuvwxyz') for _ in range(r.randint(low, high)))


def number(value):
    """A JSONSerialization value as CLIEnvironment reads it: booleans are CFBooleans, numbers NSNumbers."""
    if value is True or value is False:
        return Number(value, int(value), True)
    return Number(value != 0, int(value))


@unittest.skipUnless(sys.platform == 'darwin', 'ICU and CoreFoundation')
class CorePropertyTests(unittest.TestCase):
    def setUp(self):
        self.r = random.Random(SEED + zlib.crc32(self._testMethodName.encode()))

    # Module 1: format, layout, language (1.1-1.6, C10, C12, CE-11)

    def test_gauge_is_monotonic_with_exact_endpoints(self):
        levels = '⣀⣄⣤⣦⣶⣷⣿'
        previous = -1
        for p in range(101):
            row = render(QuotaWindow(('hours', 5), p / 100, models.UNTOUCHED), terminal=True, period_width=2)
            bar = [part for part in row.split(' ') if part][1]
            self.assertEqual(len(bar), 8, p)
            if p == 0:
                self.assertEqual(bar, '⣀' * 8)
            elif p == 100:
                self.assertEqual(bar, '⣿' * 8)
            else:
                self.assertNotIn(bar, ('⣀' * 8, '⣿' * 8))
            units = sum(levels.index(c) for c in bar)
            self.assertGreaterEqual(units, previous, p)
            previous = units

    def test_columns_period_labels_and_neutral_reset_field(self):
        r, now = self.r, 1797304080.0
        captions = ['', '5小时', '每周', '每日', '14d', 'Sonnet', '\x1b[31mEvil\nLine\x1b[0m', '中文标题']
        for _ in range(300):
            p = r.randint(0, 100)
            period = r.choice([('minutes', r.randint(1, 999)), ('hours', r.randint(1, 99)), ('days', r.randint(1, 30)),
                               UNKNOWN_PERIOD, ('days', 0), ('hours', -r.randint(1, 99))])
            state = r.choice([models.UNTOUCHED, models.UNKNOWN, models.Scheduled(now + r.randint(-3600, 2_000_000)),
                              models.Scheduled(100.0)])
            window = QuotaWindow(period, p / 100, state, r.choice(captions))
            plain = QuotaWindow(period, p / 100, state)
            label = period_label(window)
            self.assertEqual(label, period_label(plain), 'the caption changed the period label')
            if period == UNKNOWN_PERIOD or period[1] <= 0:
                self.assertEqual(label, '??')
            else:
                self.assertTrue(len(label) >= 2 and label[-1] in '𝚍𝚑𝚖', label)
            width = max(2, len(label) + r.randint(0, 3))
            line = render(window, terminal=True, period_width=width, now=now).split('\n')[-1]
            self.assertEqual(line.index('%'), 13 + width, line)
            self.assertEqual(line.index('·'), 15 + width, line)
            self.assertTrue(all(not c.isspace() or c == ' ' for c in line), line)
            for english in (False, True):
                heading = quota_heading(english, terminal=True, period_width=width)
                start = len(heading) - len('Resets in' if english else '距重置')
                self.assertEqual(sum(1 if c.isascii() else 2 for c in heading[:start]), 17 + width)
            chat = render(window, terminal=False, period_width=width, now=now).split('\n')[-1]
            self.assertNotIn('  ', chat)
            if '·' in chat:
                field = chat[chat.index('·') + 1:]
                self.assertNotIn('—', field)
                self.assertFalse(any(0x4E00 <= ord(c) <= 0x9FFF for c in field), field)

    def test_group_titles_unique_bounded_and_idempotent(self):
        window = QuotaWindow(('days', 1), 1, models.UNTOUCHED)
        pool = ['', '   ', '\xa0', 'Gemini Pro', 'Gemini Pro (1)', 'Gemini Pro (2)', 'Gemini 3 Pro Previe Alpha',
                'Gemini 3 Pro Previe Beta', 'Gemini ' + 'x' * 30, 'A (1)', 'A', '中文分组 名称 测试 长标题 截断边界']
        for _ in range(300):
            k = self.r.randint(0, 20)
            titles = group_titles([QuotaGroup(self.r.choice(pool), [window]) for _ in range(k)])
            self.assertEqual(len(titles), k)
            self.assertEqual(len(set(titles)), k, titles)
            for title in titles:
                self.assertLessEqual(grapheme_count(title), models.TITLE_LIMIT, title)
                self.assertNotIn('  ', title)
                self.assertFalse(title.startswith(' ') or title.endswith(' '), repr(title))
            self.assertEqual(group_titles([QuotaGroup(t, [window]) for t in titles]), titles)

    def test_language_preference_and_fallthrough(self):
        r = self.r
        neutrals = [None, '', 'auto', 'AUTO', 'C', 'C.UTF-8', 'POSIX', 'und', 'und-Latn', 'UTF-8', 'utf-8', '  C  ']
        zh_tags = ['zh', 'ZH', 'zh-CN', 'zh_TW.UTF-8', 'zho', 'cmn-Hans', 'yue_HK']
        en_tags = ['en', 'en_US.UTF-8', 'fr-FR', 'ja_JP', 'de@euro', 'pt-BR']
        for _ in range(300):
            neutral, zh, en = r.choice(neutrals), r.choice(zh_tags), r.choice(en_tags)
            self.assertFalse(use_english(neutral, {'LC_ALL': r.choice(neutrals) or '', 'LANG': zh}, [en]))
            self.assertTrue(use_english(neutral, {'LC_ALL': r.choice(neutrals) or '', 'LANG': en}, [zh]))
            self.assertFalse(use_english(zh, {'LC_ALL': en, 'LANG': en}, [en]))
            self.assertTrue(use_english(en, {'LC_ALL': zh, 'LANG': zh}, [zh]))
            valid = r.choice(['', 'auto', 'AUTO', 'zh', 'en', 'zh-CN', 'zh_Hans_CN', 'pt-BR', 'yue'])
            self.assertTrue(is_language_preference(valid), valid)
            for bad in (valid + '\n', valid + '\r\n', '-' + word(r, 1, 4), '../' + valid, valid + ' extra', 'x', 'abcd',
                        'zh-toolongsubtag9', '\u212ao', 'e\u017f', 'en-\u212a'):
                self.assertFalse(is_language_preference(bad), repr(bad))

    # Module 2: sanitizer and models (2.1-2.4)

    def test_sanitizer(self):
        chunks = ['a', 'Z', ' ', '\t', '\n', '\r\n', '\x00', '\x07', '\x0b', '\x0c', '\x7f', '\x85', '\x9b31m', '\x1b[31m',
                  '\x1b[0m', '\x1b[\x1b[31m31m', '\x1b]0;t\x07', '\x1b]0;unclosed', '\u2028', '\u2029', '\u202e', '\u2066',
                  '\u200e', '\u061c', '\u0301', '\u0600', '\u200d', '中', '文', '🇺🇸']
        forbidden = {0x7F, 0x2028, 0x2029, 0x200E, 0x200F, 0x061C, *range(0x80, 0xA0), *range(0x202A, 0x202F), *range(0x2066, 0x206A)}
        for _ in range(500):
            text = ''.join(self.r.choice(chunks) for _ in range(self.r.randint(0, 24)))
            limit = self.r.randint(-2, 40)
            out = sanitize_text(text, limit)
            self.assertEqual(sanitize_text(out, limit), out, repr(text))
            self.assertLessEqual(grapheme_count(out), max(0, limit))
            self.assertFalse('  ' in out or out.startswith(' ') or out.endswith(' '), repr(out))
            self.assertFalse(any(ord(c) < 0x20 or ord(c) in forbidden for c in out), repr(out))

    def test_failure_classification(self):
        r = self.r
        for _ in range(300):
            secret = f'SECRET-{r.getrandbits(64)}'
            embedded = f'{word(r, 1, 5)}{r.choice(["tls", "dns"])}{word(r, 1, 5)} {secret}'
            error = classify_failure(embedded)
            self.assertEqual(error.kind, models.PROCESS_FAILED, embedded)
            self.assertNotIn(secret, repr(error) + str(error))
            sep = r.choice([' ', '_', '-', ':', '/'])
            whole = f'err{sep}{r.choice(["TLS", "DNS"])}{sep}failure {secret}'
            self.assertEqual(classify_failure(whole).kind, models.NETWORK_FAILURE, whole)
            self.assertNotEqual(classify_failure(f'HTTP 407 Proxy Unauthorized {secret}').kind, models.AUTH_REQUIRED)
            self.assertEqual(classify_failure(f'TLS certificate authority expired {secret}').kind, models.NETWORK_FAILURE)
            self.assertEqual(classify_failure(f'failed to parse design in file {secret}').kind, models.PROCESS_FAILED)
            self.assertEqual(classify_failure(f'dial tcp failed; context deadline exceeded; HTTP/2 401 {secret}').kind,
                             models.AUTH_REQUIRED)
            self.assertEqual(classify_failure(f'connection refused; request timeout {secret}').kind, models.TIMEOUT)
        for provider in models.PROVIDERS:
            self.assertIn('login', provider.login_hint)
        self.assertEqual([p.config_variable for p in models.PROVIDERS], ['CODEX_HOME', 'CLAUDE_CONFIG_DIR', None])
        self.assertEqual(models.ANTIGRAVITY.login_hint, 'agy login')

    def test_numeric_and_epoch_extremes(self):
        nan, inf = float('nan'), float('inf')
        for _ in range(300):
            fraction = models.clamp_fraction(self.r.choice([nan, inf, -inf, -0.0, -1e9, 0.0, 0.5, 0.999, 1.0, 1e9,
                                                            self.r.randint(-500, 500) / 100]))
            self.assertTrue(0 <= fraction <= 1)
            epoch = self.r.choice([None, nan, inf, -inf, 0, 86_400, 86_401, 1797304080, 4_102_444_799, 4_102_444_800, 1e15])
            state = models.reset_state(epoch, fraction)
            self.assertTrue(render(QuotaWindow(('hours', 5), fraction, state), now=1797304080.0))

    # Module 3: Claude Code (3.1-3.10, C6, C7, CE-3, CE-12)

    def test_claude_progress_fields_and_hyphenated_zones(self):
        now, midnight = parse_iso8601('2026-12-14T19:08:00-08:00'), parse_iso8601('2026-12-15T00:00:00-08:00')
        seps, fillers = [' · ', ' • ', ' | ', ' - ', ' – '], ['8m of 5h', 'day 5 of 7', '第 5 天 / 共 7 天', '1h 23m elapsed']
        for _ in range(200):
            r = self.r
            suffix = ''.join(r.choice(seps) + r.choice(fillers) for _ in range(r.randint(0, 3)))
            zone = r.choice(['America/Los_Angeles', 'America/Port-au-Prince'])
            when = 'Dec 15 at 12am' if zone == 'America/Los_Angeles' else 'Dec 15 at 3am'
            tail = r.choice([' · extra', ' | tail', '']) if r.random() < 0.5 else ''
            line = f'Current session: {r.randint(0, 100)}% used{suffix}{r.choice(seps)}resets {when} ({zone}){tail}'
            windows, _ = claude_code.parse_usage_text(line, now)
            self.assertEqual(len(windows), 1, line)
            self.assertIsInstance(windows[0].reset_state, models.Scheduled, line)
            self.assertEqual(windows[0].reset_state.epoch, midnight, line)

    def test_claude_model_call_always_wins(self):
        now = parse_iso8601('2026-12-14T19:08:00-08:00')
        signals = ['{"num_turns":1,"result":{}}', '{"num_turns":"2","result":[]}', '{"total_cost_usd":0.001,"is_error":"weird"}',
                   '{"total_cost_usd":"0.05"}', '{"local_command":"compact","result":"ok"}']
        for _ in range(250):
            r, signal, mode = self.r, self.r.choice(signals), self.r.randint(0, 2)
            if mode == 0:
                data = b''.join(b'{"type":"status"}\n' for _ in range(r.randint(0, 3)))
                data += b'\xff\xfe\x80\n' if r.random() < 0.5 else b''
                data += signal.encode() + b'\n' + b''.join(b'{"debug":"done"}\n' for _ in range(r.randint(0, 3)))
                data += b'\xfe\xff\n' if r.random() < 0.5 else b''
            elif mode == 1:
                data = f'[\n{signal},\n{{"num_turns":0,"result":"Current session: 1% used"}}\n]'.encode()
            else:
                data = b'WARN: startup\n{\n  "num_turns": 1,\n  "result": {}\n}\n'
            with self.assertRaises(claude_code.ModelCallDetected, msg=repr(data)):
                claude_code.parse_usage_command_output(data, b'', 0, now)

    def test_claude_overage_is_affirmative_only(self):
        now = parse_iso8601('2026-12-14T19:08:00-08:00')
        negatives = ['Not using your overages', "You're not using your overages.", 'Using your overages is disabled',
                     'Never using your overages', "What's contributing to your usage\nUsing your overages"]
        for _ in range(150):
            self.assertFalse(claude_code.parse_usage_text('Current session: 5% used\n' + self.r.choice(negatives), now)[1])
            positive = self.r.choice(['Using your overages', "You're using your overages.",
                                      'You are currently using your overages!', 'now using your overages'])
            text = f"Current session: 5% used\n  {positive}  \nWhat's contributing to your usage"
            self.assertTrue(claude_code.parse_usage_text(text, now)[1], positive)

    def test_claude_reset_text_zones_months_and_dst(self):
        now = parse_iso8601('2026-12-14T19:08:00-08:00')
        parse = claude_code.parse_reset_text
        for _ in range(200):
            r = self.r
            self.assertIsNone(parse(f'Dec 15 at 12am (Mars/{word(r, 4, 10)})', now))
            bogus = r.choice(['Jan', 'Feb', 'Mar', 'Apr', 'Jun', 'Dec']) + word(r, 2, 5)
            self.assertIsNone(parse(f'{bogus} 15 at 8pm (UTC)', now), bogus)
            self.assertIsNone(parse(r.choice(['Feb 30 at 1pm (UTC)', 'Apr 31 at 1pm (UTC)', 'Feb 29, 2026 at 1pm (UTC)']), now))
            self.assertIsNone(parse('Mar 8 at 2:30am (America/Los_Angeles)', parse_iso8601('2026-03-08T09:00:00Z')))
            fall = parse_iso8601('2026-11-01T08:45:00Z')
            hit = parse('1:30am (America/Los_Angeles)', fall)
            self.assertIsNotNone(hit)
            self.assertLess(abs(hit - fall - 2700), 1, 'DST fall-back must pick the repeated hour')
            when = f'Dec {r.randint(1, 28)} at {r.randint(1, 12)}:{r.randint(0, 59):02d}{r.choice(["am", "pm"])} (UTC)'
            found = parse(when, now)
            if found is not None:
                self.assertLessEqual(abs(found - now), claude_code.MAX_UNDATED_RESET_DISTANCE)

    def test_claude_exit_zero_errors_and_scopes(self):
        now = parse_iso8601('2026-12-14T19:08:00-08:00')
        for _ in range(150):
            with self.assertRaises(models.ProviderError) as caught:
                claude_code.parse_usage_command_output(b'{"result":"Request timed out"}', b'', 0, now)
            self.assertEqual(caught.exception.kind, models.TIMEOUT)
            trailing = b'{"result":"Current session: 10% used"}\n{"debug":"done"}\n'
            snapshot = claude_code.parse_usage_command_output(trailing, b'', 0, now)
            self.assertEqual(snapshot.groups[0].windows[0].remaining_percent, 90)
            prefix = 'X' * self.r.randint(16, 30)
            text = (f'Current week (中文模型{self.r.randint(1, 9)}): 10% used\nCurrent week (5小时): 20% used\n'
                    f'Current week (5分钟): 30% used\nCurrent week ({prefix} A): 40% used\nCurrent week ({prefix} B): 50% used')
            windows, _ = claude_code.parse_usage_text(text, now)
            self.assertEqual(len(windows), 5, [w.caption for w in windows])
            self.assertTrue(all(grapheme_count(w.caption) <= 16 for w in windows))

    # Module 4: Codex (4.1-4.2, C9)

    def test_codex_groups_order_periods_and_rpc_safety(self):
        for _ in range(250):
            r = self.r
            n_empty, n_valid = r.randint(0, 8), r.randint(1, 24)
            by_id = {f'aaa-empty-{i}': (None, None, None, None) for i in range(n_empty)}
            has_codex = r.random() < 0.5
            if has_codex:
                by_id['codex'] = ('codex', None, (float(r.randint(-10, 120)), r.randint(1, 20000), None), None)
            for i in range(n_valid - 1 if has_codex else n_valid):
                used = float('nan') if r.randint(0, 9) == 0 else float(r.randint(-5, 110))
                by_id[f'limit-{i:02d}'] = (None, f'Pool {i}', (used, r.randint(-10, 20000), None), None)
            snapshot = codex.parse_rate_limits_result(None, by_id)
            self.assertEqual(len(snapshot.groups), min(n_valid, 16))
            self.assertTrue(all(group.windows for group in snapshot.groups))
            if has_codex:
                self.assertEqual(snapshot.groups[0].short_title, 'Codex')
            minutes = r.randint(-50, 30000)
            result = codex.period(minutes, ('hours', 5))
            if minutes <= 0:
                self.assertEqual(result, ('hours', 5))
            else:
                self.assertNotEqual(result, UNKNOWN_PERIOD)
            self.assertIsNone(codex.parse_jsonrpc_line(b'{"jsonrpc":"2.0","id":true,"result":{}}'))
            self.assertIsNone(codex.parse_jsonrpc_line(b'{"jsonrpc":"2.0","id":1,"method":"notify"}'))

    # Module 5: Antigravity (5.1-5.5, C4, C5, 4.3B)

    def test_antigravity_groups_sorting_errors_and_extraction(self):
        for _ in range(200):
            r = self.r
            n_gemini, n_empty = r.randint(1, 20), r.randint(0, 5)
            groups = [f'{{"name":"Gemini Empty {i}","buckets":[]}}' for i in range(n_empty)]
            groups.append('{"name":"Claude / Gemini","buckets":[{"id":"x","window":"5h","remaining_fraction":0.5}]}')
            groups.append('{"name":"GPT-5 Gemini","buckets":[{"id":"y","window":"5h","remaining_fraction":0.5}]}')
            for i in range(n_gemini):
                ws = r.choice([' ', '\\t', '  '])
                groups.append(f'{{"name":"Gemini {i}","buckets":[{{"id":"w","window":"{ws}WEEKLY{ws}","remaining_fraction":0.8}},'
                              f'{{"id":"d","window":"{ws}1D{ws}","remaining_fraction":0.6}},'
                              f'{{"id":"h","window":"{ws}5H{ws}","remaining_fraction":0.9}},'
                              f'{{"id":"n","name":"每周","remaining_fraction":0.4}}]}}')
            payload = ('{"tier":{"nested":true},"plan":123,"status":"SUCCESS","command":{"data":{"groups":['
                       + ','.join(groups) + ']}}}')
            snapshot = antigravity.parse_usage_output(payload)
            self.assertEqual(len(snapshot.groups), min(n_gemini, 16))
            self.assertEqual([w.period for w in snapshot.groups[0].windows],
                             [('hours', 5), ('days', 1), ('days', 7), UNKNOWN_PERIOD])
            prefix, suffix = 'I1214 log "stray { unclosed\n{"status":"starting"}\n', '\nI1214 finished }\n'
            body = ('{"status":"SUCCESS","command":{"data":{"groups":[{"name":"Gemini \\u0301","buckets":'
                    '[{"id":"a","window":"daily","remaining_fraction":0.5}]}]}}}')
            self.assertEqual(antigravity.extract_last_json_object(prefix + body + suffix), body)
            self.assertEqual(antigravity.extract_last_json_object('log {\n{"message":"Unauthorized"}\n'),
                             '{"message":"Unauthorized"}')
            noise = 'I1206 starting component\n' * 12
            verbose = noise + "HTTP/2 401 Unauthorized\nNotice: offline mode\nError: exit status 1\nRun 'agy usage --help'\n"
            detail = antigravity.extract_meaningful_error_detail(verbose)
            self.assertEqual(classify_failure(detail).kind, models.AUTH_REQUIRED, detail)

    # Module 6: CLI environment and bounded buffers (6.1-6.5, C1, C8)

    def test_system_proxy_rejects_injection_booleans_and_bad_hosts(self):
        for _ in range(250):
            injected = system_proxy_environment({'HTTPEnable': number(1), 'HTTPProxy': '127.0.0.1\n', 'HTTPPort': number(8080),
                                                 'HTTPSEnable': number(1), 'HTTPSProxy': '::1\n', 'HTTPSPort': number(8080)})
            self.assertEqual(injected, {})
            self.assertEqual(system_proxy_environment({'HTTPEnable': number(True), 'HTTPProxy': '127.0.0.1',
                                                       'HTTPPort': number(True)}), {})
            for host in ('..', '.', '---', '-a.com', 'a-.com', ':::', '1::2::3', 'a:b', 'host name'):
                settings = {'HTTPEnable': number(1), 'HTTPProxy': host, 'HTTPPort': number(self.r.randint(1, 65535))}
                self.assertEqual(system_proxy_environment(settings), {}, host)
            mapped = system_proxy_environment({'HTTPEnable': number(1), 'HTTPProxy': '::ffff:127.0.0.1', 'HTTPPort': number(8080),
                                               'ExceptionsList': ['example.com\n', '*.local']})
            self.assertEqual(mapped['HTTP_PROXY'], 'http://[::ffff:127.0.0.1]:8080')
            self.assertNotIn('\n', mapped.get('NO_PROXY', ''))
            self.assertIn('.local', mapped.get('NO_PROXY', ''))

    def test_safe_directories_refuse_temp_links_traversal_and_nul(self):
        with tempfile.TemporaryDirectory(prefix='aq-prop-') as folder:
            hop = Path(folder)/'hop2'
            hop.symlink_to('/usr/bin')
            self.assertIsNone(safe_canonical_directory(str(hop), False))
        self.assertIsNone(safe_canonical_directory('/usr/bin/../bin', False))
        self.assertIsNone(safe_canonical_directory('/usr/bin\0/tmp', False))
        self.assertEqual(safe_canonical_directory('/usr/bin', False), '/usr/bin')

    def test_bounded_buffer(self):
        for _ in range(250):
            cap = self.r.randint(1, 128)
            buffer = BoundedBuffer(cap)
            self.assertFalse(buffer.append(b''))
            total = 0
            for _ in range(self.r.randint(1, 10)):
                chunk = bytes(self.r.choice([0x61, 0x62, 0x20, 0x0A, 0xE4, 0xB8, 0xAD]) for _ in range(self.r.randint(0, 40)))
                total += len(chunk)
                buffer.append(chunk)
            data, exceeded = buffer.snapshot()
            self.assertEqual(len(data), min(total, cap))
            self.assertEqual(exceeded, total > cap)
            if exceeded and not any(b in (0x20, 0x0A) for b in data):
                self.assertEqual(buffer.safe_utf8_text(), '', 'a truncated single token must be dropped')

    # Module 9: v3.0.0 fixes & invariant audit counterexamples (CE-1..CE-21)

    def test_jsonvalue_grammar_depth_surrogates_numbers_and_spans(self):
        r = self.r
        # Unterminated top-level string with escape rejected; nesting limit 64 containers (65 rejected, 64+leaf rejected)
        self.assertIs(jsonvalue.parse(b'"a\\"b'), jsonvalue.MISSING)
        self.assertIsNot(jsonvalue.parse(b'[' * 64 + b']' * 64), jsonvalue.MISSING)
        self.assertIs(jsonvalue.parse(b'[' * 65 + b']' * 65), jsonvalue.MISSING)
        self.assertIs(jsonvalue.parse(b'[' * 64 + b'1' + b']' * 64), jsonvalue.MISSING)
        # Lone surrogates, NaN/Infinity/overflow rejected; -0 keeps sign; Int64 bounds exact
        for bad in (b'"\\ud800"', b'"\\udfff"', b'NaN', b'Infinity', b'-Infinity', b'1e400', b'{"a":1,}'):
            self.assertIs(jsonvalue.parse(bad), jsonvalue.MISSING, bad)
        neg0 = jsonvalue.parse(b'-0')
        self.assertTrue(isinstance(neg0, float) and math.copysign(1.0, neg0) < 0)
        self.assertEqual(jsonvalue.int64(jsonvalue.parse(b'9223372036854775807')), (1 << 63) - 1)
        self.assertEqual(jsonvalue.int64(jsonvalue.parse(b'-9223372036854775808')), -(1 << 63))
        self.assertIsNone(jsonvalue.int64(jsonvalue.parse(b'9223372036854775808')))
        self.assertIsNone(jsonvalue.int64(jsonvalue.parse(b'true')))

        # Reference byte-level object scanner (oracle matching Swift scanJSONObjectSpans) vs scan_object_spans
        def ref_spans(data):
            spans, depth, in_str, esc, start = [], 0, False, False, -1
            for i, b in enumerate(data):
                if depth > 0 and in_str:
                    if esc:
                        esc = False
                    elif b == 92:
                        esc = True
                    elif b == 34:
                        in_str = False
                elif depth > 0 and b == 34:
                    in_str = True
                elif b == 123:
                    if depth == 0:
                        start = i
                    depth += 1
                elif b == 125 and depth > 0:
                    depth -= 1
                    if depth == 0 and start >= 0:
                        spans.append((start, i + 1))
                        start = -1
            return spans, depth

        pieces = [b'{"k":"v"}', b'{"a":{"b":[1,2,"}\\"{"],"c":"\\u00e9"}}', b'log prefix ', b'\n',
                  b'{"x":"hello \\\\"}', b'stray "quote ', b'unclosed { ', b'{"bad":NaN}', b'{"trail":1,}',
                  b'\xe4\xb8\xad', b'{"n":42}']
        for _ in range(500):
            buf = b''.join(r.choice(pieces) for _ in range(r.randint(1, 10)))
            self.assertEqual(jsonvalue.scan_object_spans(buf), ref_spans(buf), repr(buf))
        # Deep pure-ASCII nesting must fall back to iterative scanning instead of raising RecursionError
        deep = b'{"a":' * 1500 + b'1' + b'}' * 1500
        self.assertEqual(jsonvalue.scan_object_spans(deep), ref_spans(deep))
        self.assertIs(jsonvalue.parse(b'{"big":' + b'9' * 5000 + b'}'), jsonvalue.MISSING)

    def test_codex_canonical_duplicate_keys_last_wins_ce18(self):
        r = self.r
        pairs = [('\u00e9', 'e\u0301'), ('\u00fc', 'u\u0308'), ('\u00f1', 'n\u0303'), ('\u00e0', 'a\u0300')]
        for _ in range(150):
            nfc, nfd = r.choice(pairs)
            first_used, last_used = r.randint(0, 100), r.randint(0, 100)
            a, b = (nfc, nfd) if r.random() < 0.5 else (nfd, nfc)
            raw = (f'{{"jsonrpc":"2.0","id":2,"result":{{"rateLimitsByLimitId":{{'
                   f'"{a}":{{"primary":{{"usedPercent":{first_used}}}}},'
                   f'"{b}":{{"primary":{{"usedPercent":{last_used}}}}}}}}}}}').encode('utf-8')
            snap = codex.parse_jsonrpc_line(raw)
            self.assertIsNotNone(snap)
            self.assertEqual(len(snap.groups), 1, raw)
            self.assertEqual(snap.groups[0].windows[0].remaining_percent, models.rounded(100 - last_used))

    def test_claude_19_digit_overflow_and_noisy_model_call_ce1(self):
        r, now = self.r, parse_iso8601('2026-12-14T19:08:00-08:00')
        # 19..40 digits after colon must never crash and must treat that line as unreadable
        for _ in range(100):
            digits = str(r.randint(1, 9)) + ''.join(str(r.randint(0, 9)) for _ in range(r.randint(18, 39)))
            windows, _ = claude_code.parse_usage_text(f'Current session: {digits}% used\n', now)
            self.assertEqual(windows, [], digits)
        # CE-1: noisy model-call JSON + later clean valid usage JSON MUST still raise ModelCallDetected
        noisy_prefixes = [b'WARN ', b'DEBUG [init]: ', b'\xff\xfe ', b'prefix {"ok":true} ']
        call_objs = [b'{"num_turns":1}', b'{"total_cost_usd":0.01}', b'{"local_command":"compact"}', b'{"num_turns":"3"}']
        for _ in range(150):
            clean = b'{"is_error":false,"num_turns":0,"result":"Current session: ' + str(r.randint(0, 100)).encode() + b'% used"}'
            first = r.choice(noisy_prefixes) + r.choice(call_objs)
            payload = (first + b'\n' + clean + b'\n') if r.random() < 0.5 else (clean + b'\n' + first + b'\n')
            with self.assertRaises(claude_code.ModelCallDetected, msg=repr(payload)):
                claude_code.parse_usage_command_output(payload, b'', 0, now)
        # Deep ASCII JSON noise must never crash scan_object_spans and bypass model-call detection
        deep_noise = b'WARN ' + b'{"a":' * 1500 + b'1' + b'}' * 1500 + b' {"num_turns":1}'
        with self.assertRaises(claude_code.ModelCallDetected):
            claude_code.parse_usage_command_output(deep_noise, b'', 0, now)
        # Non-standard numeric strings must not pass string number parsing
        self.assertIsNone(claude_code._string_number('nan(\u212a)'))
        self.assertIsNone(claude_code._string_number('1_0'))

    def test_claude_dst_30min_multi_transition_and_span_cache_ce2_ce3_ce6(self):
        r = self.r
        # CE-2: Australia/Lord_Howe 30-minute fall-back (02:00 +11:00 -> 01:30 +10:30 on 2027-04-04)
        t1 = parse_iso8601('2027-04-04T01:45:00+11:00')
        t2 = parse_iso8601('2027-04-04T01:45:00+10:30')
        for days_after in (10, 40, 100, 150):
            now_after = t2 + days_after * 86_400
            self.assertEqual(claude_code.parse_reset_text('Apr 4 2027 1:45am (Australia/Lord_Howe)', now_after), t2)
        for days_before in (10, 40, 100, 150):
            now_before = t1 - days_before * 86_400
            self.assertEqual(claude_code.parse_reset_text('Apr 4 2027 1:45am (Australia/Lord_Howe)', now_before), t1)
        # CE-3: Africa/Casablanca multi-transition Ramadan span uses exact zone.offset(now)
        from agent_quota import tz as tzmod
        casa = tzmod.from_identifier('Africa/Casablanca')
        cur, transitions = parse_iso8601('2026-01-01T00:00:00Z'), []
        for _ in range(8):
            nxt = casa.next_transition(cur)
            if nxt is None or nxt > parse_iso8601('2028-01-01T00:00:00Z'):
                break
            transitions.append(nxt); cur = nxt + 1
        pair = next(((a, b) for a, b in zip(transitions, transitions[1:]) if b - a < 70 * 86_400), None)
        self.assertIsNotNone(pair)
        t_after = float(int(pair[1] // 86_400 + 2) * 86_400 + 23 * 3600 + 30 * 60)
        got = claude_code.parse_reset_text('11:45pm (Africa/Casablanca)', t_after)
        expected = 23 * 3600 + 15 * 60 if casa.offset(t_after) == 3600 else 15 * 60
        self.assertIsNotNone(got)
        self.assertLess(abs((got - t_after) - expected), 1.0)
        # CE-5 & CE-6: poisoning with 100 invalid TZ names cannot block valid TZ caching or grow unbounded
        claude_code._span_cache.clear(); claude_code._bad_tz_cache.clear()
        for i in range(100):
            self.assertIsNone(claude_code.parse_reset_text(f'3pm (Mars/Bogus_{i}_{r.randint(1,999)})', 1_800_000_000.0))
        self.assertLessEqual(len(claude_code._bad_tz_cache), 64)
        self.assertIsNotNone(claude_code.parse_reset_text('3pm (America/Los_Angeles)', 1_800_000_000.0))
        self.assertIn(b'America/Los_Angeles', claude_code._span_cache)

    def test_group_titles_prepend_idempotence_ce8(self):
        r, w = self.r, QuotaWindow(('days', 1), 1, models.UNTOUCHED)
        pool = ['\u0600', '\u0601', '\u0600\u0600', '\u0600 ', ' \u0600', '\u0600A', 'A\u0600', '\u0301', '\u200d', '🇺🇸', '']
        for _ in range(250):
            k = r.randint(1, 12)
            groups = [QuotaGroup(''.join(r.choice(pool) for _ in range(r.randint(1, 4))), [w]) for _ in range(k)]
            titles = group_titles(groups)
            self.assertEqual(len(titles), k)
            self.assertEqual(len(set(titles)), k, titles)
            self.assertTrue(all(grapheme_count(t) <= models.TITLE_LIMIT for t in titles))
            self.assertEqual(group_titles([QuotaGroup(t, [w]) for t in titles]), titles)

    def test_natural_key_strict_weak_ordering_ce19(self):
        r = self.r
        # Explicit historical cycle counterexample + randomized triples
        tokens = ['00a', '000', '0b', 'v20.1.0', 'v20.01.0', 'v20.2.0', 'v20.10.0', '0', '00', '0a', 'a0', 'a00']
        for _ in range(40):
            tokens.append(''.join(r.choice('0129abv.-') for _ in range(r.randint(0, 8))))
        keys = [environment._natural_key(s) for s in tokens]
        for _ in range(500):
            a, b, c = r.choice(keys), r.choice(keys), r.choice(keys)
            self.assertFalse(a < a)
            if a < b:
                self.assertFalse(b < a)
            if a < b and b < c:
                self.assertTrue(a < c)
        # Sorting is permutation-invariant
        sample = list(dict.fromkeys(tokens))[:25]
        expected = sorted(sample, key=environment._natural_key, reverse=True)
        for _ in range(20):
            shuffled = list(sample); r.shuffle(shuffled)
            self.assertEqual(sorted(shuffled, key=environment._natural_key, reverse=True), expected)

    def test_termination_guard_concurrent_invariants_ce21(self):
        r = self.r

        class FakeProc:
            def __init__(self, exit_after):
                self.pid = -1
                self.returncode = None
                self._exit_after = exit_after
                self.signals = []
                self.waited = False
                self._lock = threading.Lock()

            def poll(self):
                with self._lock:
                    if self.returncode is None and len(self.signals) >= self._exit_after:
                        self.returncode = 0
                    return self.returncode

            def send_signal(self, sig):
                with self._lock:
                    assert not self.waited, 'signal sent after wait/reap (PID reuse hazard!)'
                    self.signals.append(sig)
                    if sig == 9 or len(self.signals) >= self._exit_after:
                        self.returncode = -sig

            def wait(self):
                with self._lock:
                    self.waited = True
                    if self.returncode is None:
                        self.returncode = 0
                    return self.returncode

        for _ in range(100):
            proc = FakeProc(exit_after=r.choice([0, 1, 2, 99]))
            guard = TerminationGuard(proc)
            reasons_seen = []

            def worker(action):
                if action == 'abort':
                    guard.abort(r.choice([process.TIMEOUT, process.CANCELLED, process.OUTPUT_LIMIT_EXCEEDED]))
                elif action == 'complete':
                    guard.mark_logical_completion()
                else:
                    guard.ensure_reaped(0.0)
                reasons_seen.append(guard.stop_reason)

            threads = [threading.Thread(target=worker, args=(r.choice(['abort', 'complete', 'reap']),)) for _ in range(6)]
            for t in threads: t.start()
            for t in threads: t.join()
            guard.ensure_reaped(0.0)
            self.assertLessEqual(proc.signals.count(15), 1, 'SIGTERM sent more than once')
            non_none = [x for x in reasons_seen if x != process.NONE]
            self.assertLessEqual(len(set(non_none)), 1, f'stop_reason mutated: {non_none}')

    def test_classify_bytes_and_monotone_error_extract(self):
        r = self.r
        # Reference classify_bytes checks exact priority & suppression rules across noisy multi-line logs
        noise_pool = ['I1206 starting service', 'Notice: warm cache', 'Error: exit status 1', "Run 'agy usage --help'", 'ok line']
        cases = [
            ('HTTP/2 401 Unauthorized', models.AUTH_REQUIRED),
            ('HTTP 407 Proxy Authentication Required', models.PROCESS_FAILED),
            ('HTTP 407 Proxy Authentication Required: connection refused', models.NETWORK_FAILURE),
            ('TLS certificate authority expired', models.NETWORK_FAILURE),
            ('dial tcp: connection refused', models.NETWORK_FAILURE),
            ('context deadline exceeded', models.TIMEOUT),
        ]
        for _ in range(200):
            target_line, expected_kind = r.choice(cases)
            lines = [r.choice(noise_pool) for _ in range(r.randint(2, 12))]
            lines.insert(r.randint(0, len(lines)), target_line)
            blob = '\n'.join(lines)
            detail = antigravity.extract_meaningful_error_detail(blob)
            self.assertEqual(classify_bytes(detail.encode('utf-8')), expected_kind, (target_line, detail))
        # Cross-line suppression must match full unpruned scan (never skip auth line when 407/authority exists elsewhere)
        for sup in ('HTTP 407 Proxy error', 'certificate authority unknown'):
            blob = '\n'.join([*noise_pool, 'HTTP/2 401 Unauthorized', sup, 'I1206 done'])
            detail = antigravity.extract_meaningful_error_detail(blob)
            self.assertEqual(classify_bytes(detail.encode('utf-8')), models.AUTH_REQUIRED, (sup, detail))
        # Lowercase e/f prefix must not be mistaken for uppercase glog E/F error lines
        lower_glog = 'I1206 starting component\n' * 12 + 'e1234 not a glog error\nactual last line'
        self.assertEqual(antigravity.extract_meaningful_error_detail(lower_glog), 'actual last line')

    def test_macos_and_tz_concurrent_initialization(self):
        from agent_quota import macos, tz as tzmod
        errors = []
        for _ in range(15):
            macos._cf = macos._cfn = macos._libc = macos._proxy_cfkeys = macos._Range = None
            tzmod._abbreviations = None
            barrier = threading.Barrier(6)

            def worker(idx):
                try:
                    barrier.wait()
                    if idx % 3 == 0:
                        macos.preferred_languages()
                    elif idx % 3 == 1:
                        tzmod.from_abbreviation('UTC')
                    else:
                        macos.system_proxy_settings()
                except Exception as exc:
                    errors.append((idx, type(exc).__name__, str(exc)))

            threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(errors, [])

    def test_chat_layout_whatsapp_invariance(self):
        r, now = self.r, 1797304080.0
        wa_re = re.compile(r'[ \t]{2,}')
        for _ in range(200):
            period = r.choice([('hours', 5), ('days', 7), ('minutes', 90), UNKNOWN_PERIOD])
            state = r.choice([models.UNTOUCHED, models.UNKNOWN, models.Scheduled(now + r.randint(60, 900_000))])
            row = render(QuotaWindow(period, r.randint(0, 100) / 100, state), terminal=False, period_width=r.randint(2, 4), now=now)
            self.assertEqual(wa_re.sub(' ', row), row, repr(row))
            self.assertNotIn('  ', row)


if __name__ == '__main__':
    unittest.main()
