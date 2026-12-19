"""Port of the 2.x Swift Tests/reference/Format.swift and of renderReport / ProviderErrorKind.message (AgentQuota.swift).

docs/layout.md explains every character choice below. Read it before changing one: the same
choices must hold in the Swift version until the cutover.
"""
import time

from . import models
from .models import PROVIDERS, TITLE_LIMIT, countdown_parts
from .text import WHITESPACES_AND_NEWLINES, canonical, graphemes

CHAT = 'chat'
MONOSPACE = 'monospace'
LAYOUTS = (CHAT, MONOSPACE)


def _lower(c):
    return c + 32 if 65 <= c <= 90 else c


def use_english(preference, env=None, preferred=None):
    """The first usable language code among the preference, LC_ALL, LC_MESSAGES, LANGUAGE, LANG and
    the system's preferred languages; English unless it is Chinese (zh, zho, cmn, yue)."""
    if env is None:
        from .environment import source_environment
        env = source_environment()
    for index in range(6):
        if index == 5:
            if preferred is None:
                from .macos import preferred_languages
                preferred = preferred_languages()
            raw = preferred[0] if preferred else None
        else:
            raw = preference if index == 0 else env.get(('LC_ALL', 'LC_MESSAGES', 'LANGUAGE', 'LANG')[index - 1])
        if not raw:
            continue
        if ord(raw[0]) >= 0x80:
            start = 0
            while start < len(raw) and raw[start] in WHITESPACES_AND_NEWLINES:
                start += 1
            raw = raw[start:]
        code, started, valid = [], False, True
        for byte in raw.encode('utf-8', 'replace'):
            if not started:
                if models.is_space(byte):
                    continue
                started = True
            if byte in (95, 45, 46, 64, 58):
                break
            ch = _lower(byte)
            if ch < 97 or ch > 122 or len(code) == 3:
                valid = False
                break
            code.append(ch)
        code = bytes(code)
        if not valid or len(code) not in (2, 3) or code in (b'und', b'utf'):
            continue
        return code not in (b'zh', b'zho', b'cmn', b'yue')
    return True


def is_language_preference(value):
    """Empty, "auto" or a BCP-47-like tag (zh-CN, pt-BR): legacy Hermes quick commands pass these."""
    if not value:
        return True
    state, length, letters = 0, 0, []
    for byte in value.encode('utf-8', 'replace'):
        if state == 0:
            ch = byte | 32
            if 97 <= ch <= 122:
                if length < 4:
                    letters.append(ch)
                length += 1
                if length > 4:
                    return False
            elif byte in (45, 95) and length in (2, 3):
                state, length = 1, 0
            else:
                return False
        elif byte in (45, 95):
            if not 1 <= length <= 8:
                return False
            length = 0
        elif models.is_digit(byte) or models.is_alpha(byte):
            length += 1
            if length > 8:
                return False
        else:
            return False
    if state == 0:
        return length in (2, 3) or (length == 4 and bytes(letters) == b'auto')
    return 1 <= length <= 8


_LEVELS = '⣀⣄⣤⣦⣶⣷⣿'
_DIGITS = '𝟶𝟷𝟸𝟹𝟺𝟻𝟼𝟽𝟾𝟿'
_BLANK = '\u2800'
_FULL, _UNKNOWN, _NOW = '𝙵𝚞𝚕𝚕', '𝚄𝚗𝚔𝚗𝚘𝚠𝚗', '𝙽𝚘𝚠'
_UNITS = {'days': '𝚍', 'hours': '𝚑', 'minutes': '𝚖'}


def mono(n):
    return ''.join(_DIGITS[ord(c) - 48] for c in str(n))


def _pair(n):
    return _DIGITS[n // 10] + _DIGITS[n % 10]


def _gauge_row(p, terminal):
    units = 0 if p == 0 else 48 if p == 100 else min(47, max(1, (p * 48 + 50) // 100))
    cells = ''.join(_LEVELS[max(0, min(6, units - i * 6))] for i in range(8))
    pad = (' ' if terminal else _BLANK) * (3 - (1 if p < 10 else 2 if p < 100 else 3))
    return ' ' + cells + ' ' + pad + mono(p) + '% · '


_ROWS = {terminal: [_gauge_row(p, terminal) for p in range(101)] for terminal in (False, True)}


def quota_heading(english, terminal=False, period_width=2):
    extra = (' ' if terminal else _BLANK) * (period_width - 2) if period_width > 2 else ''
    if terminal:
        head = 'Remaining          ' if english else '剩余额度           '
    else:
        head = ('Remaining\u00a0\u00a0' + _BLANK * 8) if english else ('剩余额度' + '\u00a0' * 4 + _BLANK * 8)
    return head + extra + ('Resets in' if english else '距重置')


def group_titles(groups):
    """Sanitizing and cutting can turn distinct names into the same heading: number each copy."""
    names = [group.short_title for group in groups]
    n = len(names)
    if n <= 1:
        return names
    key = (lambda s: s) if all(name.isascii() for name in names) else canonical
    keys = [key(name) for name in names]
    counts, first_of, duplicated = [0] * n, [0] * n, False
    for i in range(n):
        previous = next((j for j in range(i) if keys[j] == keys[i]), None)
        if previous is None:
            first_of[i], counts[i] = i, 1
        else:
            first_of[i] = previous
            counts[previous] += 1
            duplicated = True
    if not duplicated:
        return names
    reserved, next_k, out = list(keys), [1] * n, []
    for i in range(n):
        root = first_of[i]
        if counts[root] <= 1:
            out.append(names[i])
            continue
        k = next_k[root]
        while True:
            tag = f'({k})'
            stem = graphemes(names[i])[:max(0, TITLE_LIMIT - len(tag) - 1)]
            while stem and stem[-1] in (' ', '\t', '\u00a0'):
                stem.pop()
            title = ''.join(stem) + ' ' + tag if stem else tag
            if key(title) not in reserved:
                reserved.append(key(title))
                next_k[root] = k + 1
                out.append(title)
                break
            k += 1
    return out


def period_label(window):
    kind, n = window.period
    unit = _UNITS.get(kind)
    return mono(n) + unit if unit is not None and n > 0 else '??'


def render(window, terminal=False, period_width=2, now=None):
    kind, major, minor = countdown_parts(window.reset_state, time.time() if now is None else now)
    label = period_label(window)
    out = [window.caption + '\n' if window.caption else '', label,
           (' ' if terminal else _BLANK) * max(0, period_width - len(label)), _ROWS[terminal][window.remaining_percent]]
    if kind == 0:
        out.append(_FULL)
    elif kind == 1:
        out.append(_UNKNOWN)
    elif kind == 2:
        out.append(_NOW)
    elif kind == 3:
        out.append((_pair(major) if major < 100 else mono(major)) + '𝚍 ' + _pair(minor) + '𝚑')
    else:
        out.append(_pair(major) + '𝚑 ' + _pair(minor) + '𝚖')
    return ''.join(out)


def error_message(kind, provider, english, mcp=False):
    if kind == models.CLI_NOT_FOUND:
        return f'Not found: {provider.cli_name}' if english else f'未找到 {provider.cli_name}'
    if kind == models.AUTH_REQUIRED:
        return f'Sign in: {provider.login_hint}' if english else f'请运行 {provider.login_hint} 登录'
    if kind == models.INVALID_CONFIGURATION:
        name = provider.config_variable
        if name is None:
            return 'Invalid or unsafe configuration directory' if english else '配置目录无效或不安全'
        return f'Invalid or unsafe {name}' if english else f'{name} 无效或不安全'
    if kind == models.PAUSED:
        if mcp:
            return ('Model call detected (may incur cost). Claude queries paused in this process. '
                    'Check your Claude CLI version before restarting.' if english else
                    '检测到模型调用（可能计费），本进程已暂停 Claude 查询。请先检查 Claude CLI 版本再重启。')
        return ('Model call detected (may incur cost). Do not retry until you check your Claude CLI version.'
                if english else '检测到模型调用（可能计费），请勿重试，先检查 Claude CLI 版本。')
    english_text, chinese_text = {
        models.NETWORK_FAILURE: ('Network unavailable', '网络不可用'),
        models.TIMEOUT: ('Timed out', '查询超时'),
        models.INVALID_RESPONSE: ('Unexpected CLI response', '无法识别返回数据'),
        models.OUTPUT_LIMIT_EXCEEDED: ('Response too large', '返回数据过大'),
        models.CANCELLED: ('Query cancelled', '查询已取消'),
    }.get(kind, ('Query failed', '查询失败'))
    return english_text if english else chinese_text


def render_report(rows, english, layout, mcp=False):
    """`rows` maps a provider id to ('snapshot', ProviderSnapshot) or ('failure', kind)."""
    terminal = layout == MONOSPACE
    widths = [len(period_label(window)) for kind, value in rows.values() if kind == 'snapshot'
              for group in value.groups for window in group.windows]
    width = max(2, max(widths, default=2))
    lines = [quota_heading(english, terminal, width)]
    for provider in PROVIDERS:
        lines.append('\n' + provider.display_name)
        kind, value = rows.get(provider.id, (None, None))
        if kind == 'failure':
            lines.append(error_message(value, provider, english, mcp))
        elif kind == 'snapshot':
            if value.using_overage:
                lines.append('⚠ Extra usage billing is active' if english else '⚠ 正在使用超额按量计费')
            visible = [group for group in value.groups if group.windows]
            if not visible:
                lines.append('No quota data' if english else '暂无额度数据')
            for group, title in zip(visible, group_titles(visible)):
                if len(visible) > 1:
                    lines.append(title)
                for window in group.windows:
                    lines.append(render(window, terminal, width))
        else:
            lines.append('Query failed' if english else '查询失败')
    return '\n'.join(lines)
