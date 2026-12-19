"""Port of the 2.x Swift Tests/reference/AgentQuota.swift: arguments, the concurrent query and the printed report."""
import os
import signal
import sys
import threading

from . import environment
from .models import PROCESS_FAILED, ProviderError
from .report import LAYOUTS, MONOSPACE, CHAT, is_language_preference, render_report, use_english

USAGE = """Agent Quota · agent-quota [zh|en] [--layout chat|monospace] | --mcp | --version | --help
agent-quota                                    Automatic language / 自动选择语言
agent-quota [zh|en] [--layout chat|monospace]  Language and layout for this query / 指定本次查询的语言和布局
agent-quota --mcp [--layout chat|monospace]    MCP server and its default layout / MCP 服务及默认布局"""

_providers = None


def providers():
    """One list for the whole process, like Swift's static providers: the Claude pause persists."""
    global _providers
    if _providers is None:
        from .providers import default_providers
        _providers = default_providers()
    return _providers


def _write(fd, text):
    view = memoryview(text.encode('utf-8'))
    while view:
        view = view[os.write(fd, view):]


def fetch_report():
    """Queries every provider at once; maps provider id → ('snapshot', s) or ('failure', kind)."""
    rows = {}

    def query(provider):
        try:
            rows[provider.provider.id] = ('snapshot', provider.fetch())
        except ProviderError as error:
            rows[provider.provider.id] = ('failure', error.kind)
        except Exception:
            rows[provider.provider.id] = ('failure', PROCESS_FAILED)

    threads = [threading.Thread(target=query, args=(provider,), daemon=True) for provider in providers()]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return rows


def _swift_argument(arg):
    """CommandLine.arguments decodes invalid UTF-8 as U+FFFD; Python keeps surrogate escapes."""
    return arg.encode('utf-8', 'surrogateescape').decode('utf-8', 'replace')


def main(argv, fixtures=False):
    environment.FIXTURES = fixtures
    args = [_swift_argument(arg) for arg in argv]

    def invalid():
        _write(2, USAGE + '\n')
        return 2

    layout = None
    if '--layout' in args:
        index = args.index('--layout')
        if index + 1 >= len(args) or args[index + 1] not in LAYOUTS:
            return invalid()
        layout = args[index + 1]
        del args[index:index + 2]
    if len(args) > 1 or '--layout' in args:
        return invalid()
    first = args[0] if args else None
    if first == '--mcp':
        from .mcp import serve
        serve(layout or CHAT, fetch_report)
        return 0
    # Swift leaves SIGPIPE at its default outside MCP: a closed stdout ends the process quietly.
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    if first == '--version' and layout is None:
        from .constants import VERSION
        _write(1, f'Agent Quota {VERSION}' + (' [offline]' if fixtures else '') + '\n')
        return 0
    if first in ('--help', '-h'):
        if layout is not None:
            return invalid()
        _write(1, USAGE + '\n')
        return 0
    if first is None or is_language_preference(first):
        selected = layout or (MONOSPACE if os.isatty(1) else CHAT)
        _write(1, render_report(fetch_report(), use_english(first), selected) + '\n')
        return 0
    return invalid()
