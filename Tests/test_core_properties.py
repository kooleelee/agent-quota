"""Property tests for the program's core (formerly Tests/PropertyTests.swift, ported with the program in 3.0).

Every historically fixed bug becomes a randomized invariant with a fixed seed; set AGENT_QUOTA_PROP_SEED to
explore other inputs. Module numbers follow the original Swift suite.
"""
import os
from pathlib import Path
import random
import sys
import tempfile
import unittest
import zlib

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agent_quota import models  # noqa: E402
from agent_quota.environment import safe_canonical_directory, system_proxy_environment  # noqa: E402
from agent_quota.macos import Number  # noqa: E402
from agent_quota.models import QuotaGroup, QuotaWindow, UNKNOWN_PERIOD, classify_failure, parse_iso8601  # noqa: E402
from agent_quota.process import BoundedBuffer  # noqa: E402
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
                        'zh-toolongsubtag9'):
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


if __name__ == '__main__':
    unittest.main()
