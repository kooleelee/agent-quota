"""Port of Sources/Format.swift and of renderReport / ProviderErrorKind.message (AgentQuota.swift).

docs/layout.md explains every character choice below. Read it before changing one: the same
choices must hold in the Swift version until the cutover.
"""
import re

from . import models
from .models import PROVIDERS, TITLE_LIMIT, UNTOUCHED, UNKNOWN, format_short_countdown
from .text import WHITESPACES, WHITESPACES_AND_NEWLINES, canonical, grapheme_prefix, trim

CHAT = 'chat'
MONOSPACE = 'monospace'
LAYOUTS = (CHAT, MONOSPACE)

_SEPARATORS = re.compile('[_\\-.@:]')
_LANGUAGE_CODE = re.compile('[a-z]{2,3}')
_PREFERENCE = re.compile('[A-Za-z]{2,3}(?:[-_][A-Za-z0-9]{1,8})*')
_PREFERRED = object()


def use_english(preference, env=None, preferred=None):
    """Only the host's preferences are available; no chat history or remote detection."""
    if env is None:
        from .environment import source_environment
        env = source_environment()
    choices = [preference, env.get('LC_ALL'), env.get('LC_MESSAGES'), env.get('LANGUAGE'), env.get('LANG'),
               _PREFERRED]
    for choice in choices:
        if choice is _PREFERRED:
            if preferred is None:
                from .macos import preferred_languages
                preferred = preferred_languages()
            choice = preferred[0] if preferred else None
        if choice is None:
            continue
        code = _SEPARATORS.split(trim(choice, WHITESPACES_AND_NEWLINES).lower(), 1)[0]
        if not _LANGUAGE_CODE.fullmatch(code) or code == 'und':
            continue
        return code not in ('zh', 'zho', 'cmn', 'yue')
    return True


def is_language_preference(value):
    """Legacy Hermes quick commands pass display.language: empty, "auto" or a BCP-47 tag such as
    zh-CN or pt-BR. Accept those as a preference; anything else is a usage error, not a query."""
    return value == '' or value.lower() == 'auto' or _PREFERENCE.fullmatch(value) is not None


# A single Unicode family for all bar cells. Padding depends on layout.
_GAUGE_LEVELS = '⣀⣄⣤⣦⣶⣷⣿'
_MONO_DIGITS = '𝟶𝟷𝟸𝟹𝟺𝟻𝟼𝟽𝟾𝟿'


def gauge(percent):
    units = 0 if percent == 0 else 48 if percent == 100 else min(47, max(1, (percent * 48 + 50) // 100))
    return ''.join(_GAUGE_LEVELS[max(0, min(6, units - cell * 6))] for cell in range(8))


def padding(count, terminal):
    """Terminals use one space per cell; chat text uses braille blanks (docs/layout.md)."""
    return (' ' if terminal else '\u2800') * count


def quota_heading(english, terminal=False, period_width=2):
    if terminal:
        gap = padding(10 if english else 11, True)
    else:
        gap = '\u00a0' * (2 if english else 4) + padding(8, False)
    space = gap + padding(max(0, period_width - 2), terminal)
    return 'Remaining' + space + 'Resets in' if english else '剩余额度' + space + '距重置'


def mono(number):
    return ''.join(_MONO_DIGITS[ord(c) - 48] for c in number if '0' <= c <= '9')


def _clock(short):
    parts = [part for part in short.split(' ') if part]
    first = parts[0] if parts else ''
    if not first or first[-1] not in 'dhm' or not re.fullmatch('[+-]?[0-9]+', first[:-1]):
        return None
    unit, major = first[-1], int(first[:-1])
    minor = 0
    if len(parts) == 2:
        minor = int(parts[1][:-1]) if re.fullmatch('[+-]?[0-9]+', parts[1][:-1]) else 0

    def pair(n):
        return mono('%02d' % n)

    if unit == 'd':
        return pair(major) + '𝚍 ' + pair(minor) + '𝚑'
    return pair(0 if unit == 'm' else major) + '𝚑 ' + pair(major if unit == 'm' else minor) + '𝚖'


def group_titles(groups):
    """Sanitization and truncation can turn distinct names into the same heading."""
    names = [group.short_title for group in groups]
    reserved = {canonical(name) for name in names}
    if len(reserved) >= len(names):
        return names
    counts = {}
    for name in names:
        counts[canonical(name)] = counts.get(canonical(name), 0) + 1
    titles = []
    for name in names:
        if counts[canonical(name)] == 1:
            titles.append(name)
            continue
        n = 1
        while True:
            suffix = f' ({n})'
            stem = trim(grapheme_prefix(name, TITLE_LIMIT - len(suffix)), WHITESPACES)
            title = stem + suffix
            if canonical(title) not in reserved:
                reserved.add(canonical(title))
                titles.append(title)
                break
            n += 1
    return titles


def period_label(window):
    kind, n = window.period
    unit = {'days': '𝚍', 'hours': '𝚑', 'minutes': '𝚖'}.get(kind)
    return '??' if unit is None else mono(str(n)) + unit


def render(window, terminal=False, period_width=2, now=None):
    label = period_label(window)
    period = label + padding(max(0, period_width - len(label)), terminal)
    prefix = window.caption + '\n' if window.caption else ''
    short = format_short_countdown(window.reset_state, now)
    digits = mono(str(window.remaining_percent))
    percent = padding(3 - len(digits), terminal) + digits + '%'
    # Reset states use the mathematical monospace alphabet in every language. It has no CJK
    # equivalents, and a row reads the same even when the host language is unknown.
    reset = {'Full': '𝙵𝚞𝚕𝚕', '--': '𝚄𝚗𝚔𝚗𝚘𝚠𝚗', 'Now': '𝙽𝚘𝚠'}.get(short) or _clock(short) or short
    return prefix + ' '.join([period, gauge(window.remaining_percent), percent, '·', reset])


def error_message(kind, provider, english, mcp=False):
    if kind == models.CLI_NOT_FOUND:
        return f'Not found: {provider.cli_name}' if english else f'未找到 {provider.cli_name}'
    if kind == models.AUTH_REQUIRED:
        return f'Sign in: {provider.login_hint}' if english else f'请运行 {provider.login_hint} 登录'
    if kind == models.INVALID_CONFIGURATION:
        # Name the variable so the user knows which override to fix.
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
    if kind == models.NOT_PORTED:
        return 'Not yet ported to Python' if english else '尚未移植到 Python'
    english_text, chinese_text = {
        models.NETWORK_FAILURE: ('Network unavailable', '网络不可用'),
        models.TIMEOUT: ('Timed out', '查询超时'),
        models.INVALID_RESPONSE: ('Unexpected CLI response', '无法识别返回数据'),
        models.OUTPUT_LIMIT_EXCEEDED: ('Response too large', '返回数据过大'),
        models.CANCELLED: ('Query cancelled', '查询已取消'),
    }.get(kind, ('Query failed', '查询失败'))
    return english_text if english else chinese_text


def render_report(rows, english, layout, mcp=False, now=None):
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
                    lines.append(render(window, terminal, width, now))
        else:
            lines.append('Query failed' if english else '查询失败')
    return '\n'.join(lines)
