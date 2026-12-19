"""Port of Sources/AgentQuota.swift: arguments, the concurrent query and the printed report.

Not ported yet: `--mcp` (Sources/MCP.swift).
"""
import os
import sys
import threading

from . import environment
from .models import PROCESS_FAILED, ProviderError
from .report import LAYOUTS, MONOSPACE, CHAT, is_language_preference, render_report, use_english

USAGE = """Agent Quota · agent-quota [zh|en] [--layout chat|monospace] | --mcp | --version | --help
agent-quota                                    Automatic language / 自动选择语言
agent-quota [zh|en] [--layout chat|monospace]  Language and layout for this query / 指定本次查询的语言和布局
agent-quota --mcp [--layout chat|monospace]    MCP server and its default layout / MCP 服务及默认布局"""


def _write(stream, text):
    stream.buffer.write(text.encode('utf-8'))
    stream.buffer.flush()


def fetch_report(providers=None):
    """Queries every provider at once; maps provider id → ('snapshot', s) or ('failure', kind)."""
    if providers is None:
        from .providers import default_providers
        providers = default_providers()
    rows = {}

    def query(provider):
        try:
            rows[provider.provider.id] = ('snapshot', provider.fetch())
        except ProviderError as error:
            rows[provider.provider.id] = ('failure', error.kind)
        except Exception:
            rows[provider.provider.id] = ('failure', PROCESS_FAILED)

    threads = [threading.Thread(target=query, args=(provider,), daemon=True) for provider in providers]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return rows


def main(argv, fixtures=False):
    environment.FIXTURES = fixtures
    args = list(argv)

    def invalid():
        _write(sys.stderr, USAGE + '\n')
        return 2

    # `--layout X` may appear anywhere, at most once, like the Claude Code /acc options.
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
        _write(sys.stderr, 'agent-quota (Python): --mcp is not ported yet; see py/README.md\n')
        return 2
    if first == '--version' and layout is None:
        from .constants import VERSION
        _write(sys.stdout, f'Agent Quota {VERSION}' + (' [offline]' if fixtures else '') + '\n')
        return 0
    if first in ('--help', '-h'):
        if layout is not None:
            return invalid()
        _write(sys.stdout, USAGE + '\n')
        return 0
    if first is None or is_language_preference(first):
        selected = layout or (MONOSPACE if os.isatty(1) else CHAT)
        _write(sys.stdout, render_report(fetch_report(), use_english(first), selected) + '\n')
        return 0
    return invalid()
