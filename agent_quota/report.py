"""Report formatting, language detection, chat/monospace layout (docs/layout.md) and group titles."""
import re, time
from . import models
from .models import PROVIDERS, TITLE_LIMIT, countdown_parts
from .text import WHITESPACES_AND_NEWLINES, canonical, graphemes, sanitize_text

CHAT, MONOSPACE, LAYOUTS = 'chat', 'monospace', ('chat', 'monospace')
_LANG_CODE = re.compile(rb'[\x20\x09-\x0d]*([A-Za-z]{2,3})(?:[_\-.@:].*)?', re.S)
_LANG_PREF = re.compile(r'(?:auto|[A-Za-z]{2,3}(?:[-_][A-Za-z0-9]{1,8})*)', re.I)
_LEVELS, _DIGITS, _BLANK = '⣀⣄⣤⣦⣶⣷⣿', '𝟶𝟷𝟸𝟹𝟺𝟻𝟼𝟽𝟾𝟿', '\u2800'
_MONO_TRANS = str.maketrans('0123456789', _DIGITS)
_UNITS, _ZH_CODES, _PERIOD_CACHE = {'days': '𝚍', 'hours': '𝚑', 'minutes': '𝚖'}, (b'zh', b'zho', b'cmn', b'yue'), {}
_PAIR = tuple(_DIGITS[i // 10] + _DIGITS[i % 10] for i in range(100))
_ERRORS = {models.NETWORK_FAILURE: ('Network unavailable', '网络不可用'), models.TIMEOUT: ('Timed out', '查询超时'),
           models.INVALID_RESPONSE: ('Unexpected CLI response', '无法识别返回数据'),
           models.OUTPUT_LIMIT_EXCEEDED: ('Response too large', '返回数据过大'), models.CANCELLED: ('Query cancelled', '查询已取消')}


def mono(n): return str(n).translate(_MONO_TRANS)


def _gauge_row(p, term):
    u = 0 if p == 0 else 48 if p == 100 else min(47, max(1, (p * 48 + 50) // 100))
    return ' ' + ''.join(_LEVELS[max(0, min(6, u - i * 6))] for i in range(8)) + ' ' + (' ' if term else _BLANK) * (2 if p < 10 else 1 if p < 100 else 0) + mono(p) + '% · '


_ROWS = {t: tuple(_gauge_row(p, t) for p in range(101)) for t in (False, True)}


def use_english(preference, env=None, preferred=None):
    if env is None: from .environment import source_environment; env = source_environment()
    for i in range(6):
        if i == 5:
            if preferred is None: from .macos import preferred_languages; preferred = preferred_languages()
            raw = preferred[0] if preferred else None
        else: raw = preference if i == 0 else env.get(('LC_ALL', 'LC_MESSAGES', 'LANGUAGE', 'LANG')[i - 1])
        if not raw: continue
        if ord(raw[0]) >= 0x80:
            s = 0
            while s < len(raw) and raw[s] in WHITESPACES_AND_NEWLINES: s += 1
            raw = raw[s:]
        if (m := _LANG_CODE.fullmatch(raw.encode('utf-8', 'replace'))) and (code := m.group(1).lower()) not in (b'und', b'utf'): return code not in _ZH_CODES
    return True

def is_language_preference(value): return not value or _LANG_PREF.fullmatch(value) is not None

def quota_heading(english, terminal=False, period_width=2):
    extra = (' ' if terminal else _BLANK) * max(0, period_width - 2)
    head = (('Remaining          ' if english else '剩余额度           ') if terminal else (('Remaining\u00a0\u00a0' if english else '剩余额度' + '\u00a0' * 4) + _BLANK * 8))
    return head + extra + ('Resets in' if english else '距重置')

def group_titles(groups):
    if len(names := [g.short_title for g in groups]) <= 1: return names
    all_ascii = all(s.isascii() for s in names); key = (lambda s: s) if all_ascii else canonical
    keys, counts = [key(s) for s in names], {}
    for k in keys: counts[k] = counts.get(k, 0) + 1
    if len(counts) == len(names): return names
    reserved, next_k, out = set(keys), {}, []
    for name, k0 in zip(names, keys):
        if counts[k0] <= 1: out.append(name); continue
        k, clusters = next_k.get(k0, 1), list(name) if all_ascii else graphemes(name)
        while True:
            tag = f'({k})'; stem = clusters[:max(0, TITLE_LIMIT - len(tag) - 1)]
            while True:
                while stem and stem[-1] in (' ', '\t', '\u00a0'): stem.pop()
                title = (''.join(stem) + ' ' + tag) if stem else tag
                if all_ascii or not stem or sanitize_text(title, TITLE_LIMIT) == title: break
                stem.pop()
            if (tk := key(title)) not in reserved: reserved.add(tk); next_k[k0] = k + 1; out.append(title); break
            k += 1
    return out

def period_label(window):
    if (hit := _PERIOD_CACHE.get(p := window.period)) is not None: return hit
    res = mono(p[1]) + u if (u := _UNITS.get(p[0])) is not None and p[1] > 0 else '??'
    if len(_PERIOD_CACHE) < 128: _PERIOD_CACHE[p] = res
    return res

def render(window, terminal=False, period_width=2, now=None):
    kind, major, minor = countdown_parts(window.reset_state, time.time() if now is None else now); label = period_label(window)
    tail = (('𝙵𝚞𝚕𝚕', '𝚄𝚗𝚔𝚗𝚘𝚠𝚗', '𝙽𝚘𝚠')[kind] if kind < 3 else
            ((_PAIR[major] if major < 100 else mono(major)) + '𝚍 ' + _PAIR[minor] + '𝚑') if kind == 3 else (_PAIR[major] + '𝚑 ' + _PAIR[minor] + '𝚖'))
    return (window.caption + '\n' if window.caption else '') + label + (' ' if terminal else _BLANK) * max(0, period_width - len(label)) + _ROWS[terminal][window.remaining_percent] + tail

def error_message(kind, provider, english, mcp=False):
    if kind == models.CLI_NOT_FOUND: return f'Not found: {provider.cli_name}' if english else f'未找到 {provider.cli_name}'
    if kind == models.AUTH_REQUIRED: return f'Sign in: {provider.login_hint}' if english else f'请运行 {provider.login_hint} 登录'
    if kind == models.INVALID_CONFIGURATION:
        n = provider.config_variable
        return ((f'Invalid or unsafe {n}' if n else 'Invalid or unsafe configuration directory') if english else (f'{n} 无效或不安全' if n else '配置目录无效或不安全'))
    if kind == models.PAUSED:
        if mcp: return ('Model call detected (may incur cost). Claude queries paused in this process. Check your Claude CLI version before restarting.' if english else '检测到模型调用（可能计费），本进程已暂停 Claude 查询。请先检查 Claude CLI 版本再重启。')
        return ('Model call detected (may incur cost). Do not retry until you check your Claude CLI version.' if english else '检测到模型调用（可能计费），请勿重试，先检查 Claude CLI 版本。')
    return _ERRORS.get(kind, ('Query failed', '查询失败'))[0 if english else 1]


def render_report(rows, english, layout, mcp=False):
    terminal, now = layout == MONOSPACE, time.time()
    width = max(2, max((len(period_label(w)) for k, v in rows.values() if k == 'snapshot' for g in v.groups for w in g.windows), default=2))
    lines = [quota_heading(english, terminal, width)]
    for p in PROVIDERS:
        lines.append('\n' + p.display_name)
        kind, val = rows.get(p.id, (None, None))
        if kind == 'failure': lines.append(error_message(val, p, english, mcp))
        elif kind == 'snapshot':
            if val.using_overage: lines.append('⚠ Extra usage billing is active' if english else '⚠ 正在使用超额按量计费')
            if not (vis := [g for g in val.groups if g.windows]): lines.append('No quota data' if english else '暂无额度数据')
            for g, title in zip(vis, group_titles(vis)):
                if len(vis) > 1: lines.append(title)
                lines.extend(render(w, terminal, width, now) for w in g.windows)
        else: lines.append('Query failed' if english else '查询失败')
    return '\n'.join(lines)
