"""The Python side of Tests/parity_probe.swift: same modes, same corpus format, same output.

Usage: python3 -I -X utf8 parity_probe.py <mode> <corpus>
"""
import json
import os
import struct
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'py'))

from agent_quota import jsonvalue as J  # noqa: E402
from agent_quota import models  # noqa: E402
from agent_quota.environment import system_proxy_environment  # noqa: E402
from agent_quota.macos import Number  # noqa: E402
from agent_quota.models import ProviderError, ProviderSnapshot, QuotaGroup  # noqa: E402
from agent_quota.providers import antigravity, claude_code, codex  # noqa: E402
from agent_quota.report import group_titles, is_language_preference, period_label, use_english  # noqa: E402
from agent_quota.text import sanitize_text  # noqa: E402


def hexed(data):
    return (data.encode('utf-8') if isinstance(data, str) else data).hex()


def bits(value):
    return format(struct.unpack('<Q', struct.pack('<d', value))[0], 'x')


def field(raw):
    return None if raw == '-' else bytes.fromhex(raw[1:])


def text(data):
    return None if data is None else data.decode('utf-8', 'replace')


def number(data):
    return float(text(data))


def describe_period(period):
    kind, n = period
    return {'minutes': 'm', 'hours': 'h', 'days': 'd'}.get(kind, 'u') + (str(n) if kind != 'unknown' else '')


def describe_state(state):
    if state is models.UNTOUCHED:
        return 't'
    if state is models.UNKNOWN:
        return 'x'
    return 's' + bits(state.epoch)


def describe(snapshot):
    parts = ['snap o=%d' % (1 if snapshot.using_overage else 0)]
    for group in snapshot.groups:
        parts.append('g ' + hexed(group.short_title))
        for w in group.windows:
            parts.append('w %s %s %s %s %s' % (describe_period(w.period), hexed(w.caption), bits(w.remaining_fraction),
                                               describe_state(w.reset_state), hexed(period_label(w))))
    return ' | '.join(parts)


def describe_error(error):
    if isinstance(error, ProviderError):
        return 'err ' + error.kind
    if isinstance(error, claude_code.ModelCallDetected):
        return 'model'
    return 'other'


def dump(v):
    if v is None:
        return 'n'
    if v is True or v is False:
        return 'T' if v else 'F'
    if type(v) is int:
        return 'i%d' % v
    if type(v) is float:
        return 'd' + bits(v)
    if type(v) is str:
        return 's' + hexed(v)
    if type(v) is J.Obj:
        return '{' + ','.join(hexed(k) + ':' + dump(x) for k, x in v) + '}'
    return '[' + ','.join(dump(x) for x in v) + ']'


def proxy_settings(data):
    """JSONSerialization values as CLIEnvironment reads them: numbers and booleans become NSNumbers."""
    def convert(value):
        if value is True or value is False:
            return Number(value, int(value), True)
        if isinstance(value, (int, float)):
            whole = 0 if value != value else int(max(min(value, 2.0 ** 63 - 1024), -2.0 ** 63))
            return Number(value != 0, whole)
        if isinstance(value, list):
            return [convert(item) for item in value]
        if isinstance(value, str):
            return value
        return object()
    try:
        settings = json.loads(data)
    except ValueError:
        return {}
    return {key: convert(value) for key, value in settings.items()} if isinstance(settings, dict) else {}


def run(mode, f):
    if mode == 'json':
        value = J.parse(f[0])
        return 'fail' if value is J.MISSING else dump(value)
    if mode == 'escape':
        return J.escaped(text(f[0])).hex()
    if mode == 'iso':
        value = models.parse_iso8601(text(f[0]))
        return '-' if value is None else bits(value)
    if mode == 'classify':
        return models.classify_bytes(f[0])
    if mode == 'sanitize':
        return hexed(sanitize_text(text(f[1]), int(number(f[0]))))
    if mode == 'lang':
        env = {key: text(d) for key, d in zip(('LC_ALL', 'LC_MESSAGES', 'LANGUAGE', 'LANG'), f[1:5]) if d is not None}
        preference, preferred = text(f[0]), [text(f[5])] if f[5] is not None else []
        return ('en' if use_english(preference, env, preferred) else 'zh') + ' ' + (
            '1' if is_language_preference(preference or '') else '0')
    if mode == 'titles':
        return ','.join(hexed(t) for t in group_titles([QuotaGroup(text(d), []) for d in f]))
    if mode == 'codex':
        try:
            outcome = codex.parse_jsonrpc_line(f[0])
        except Exception as error:
            return describe_error(error)
        return 'skip' if outcome is None else ('init' if outcome is codex.INITIALIZE_OK else describe(outcome))
    if mode == 'claude':
        try:
            return describe(claude_code.parse_usage_command_output(f[3], f[4], int(number(f[0])), number(f[1]),
                                                                   number(f[2]) != 0))
        except Exception as error:
            return describe_error(error)
    if mode == 'claude-text':
        windows, overage = claude_code.parse_usage_text(text(f[0]), number(f[1]))
        return describe(ProviderSnapshot([QuotaGroup('Claude', windows)], overage))
    if mode == 'reset':
        value = claude_code.parse_reset_text(text(f[0]), number(f[1]))
        return '-' if value is None else bits(value)
    if mode == 'agy':
        try:
            return describe(antigravity.parse_usage_output(text(f[0])))
        except Exception as error:
            return describe_error(error)
    if mode == 'agy-detail':
        return hexed(antigravity.extract_meaningful_error_detail(text(f[0])))
    if mode == 'agy-extract':
        found = antigravity.extract_last_json_object(text(f[0]))
        return '-' if found is None else hexed(found)
    if mode == 'proxy':
        env = system_proxy_environment(proxy_settings(f[0]))
        return hexed('\n'.join(f'{key}={env[key]}' for key in sorted(env)))
    return 'unknown mode'


def main():
    mode = sys.argv[1]
    with open(sys.argv[2], encoding='utf-8') as corpus:
        lines = [line for line in corpus.read().split('\n') if line]
    out = [run(mode, [field(part) for part in line.split(' ')]) for line in lines]
    sys.stdout.write(''.join(line + '\n' for line in out))


if __name__ == '__main__':
    main()
