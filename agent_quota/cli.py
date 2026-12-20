"""CLI entry point: lazy imports for fast --version/--help, concurrent queries, MCP dispatch."""
import os

USAGE = ('Agent Quota · agent-quota [zh|en] [--layout chat|monospace] | --mcp | --version | --help\n'
         'agent-quota                                    Automatic language / 自动选择语言\n'
         'agent-quota [zh|en] [--layout chat|monospace]  Language and layout for this query / 指定本次查询的语言和布局\n'
         'agent-quota --mcp [--layout chat|monospace]    MCP server and its default layout / MCP 服务及默认布局')
_LAYOUTS, _providers = ('chat', 'monospace'), None


def providers():
    global _providers
    if _providers is None: from .providers import default_providers; _providers = default_providers()
    return _providers

def _write(fd, text):
    view = memoryview(text.encode('utf-8'))
    while view: view = view[os.write(fd, view):]

def fetch_report():
    import threading; from .models import PROCESS_FAILED, ProviderError
    rows = {}
    def query(p):
        try: rows[p.provider.id] = ('snapshot', p.fetch())
        except ProviderError as err: rows[p.provider.id] = ('failure', err.kind)
        except Exception: rows[p.provider.id] = ('failure', PROCESS_FAILED)
    threads = [threading.Thread(target=query, args=(p,), daemon=True) for p in providers()]
    for t in threads: t.start()
    for t in threads: t.join()
    return rows

def main(argv, fixtures=False):
    args, layout = [a.encode('utf-8', 'surrogateescape').decode('utf-8', 'replace') for a in argv], None
    if '--layout' in args:
        i = args.index('--layout')
        if i + 1 >= len(args) or args[i + 1] not in _LAYOUTS: return _write(2, USAGE + '\n') or 2
        layout = args[i + 1]; del args[i:i + 2]
    if len(args) > 1 or '--layout' in args: return _write(2, USAGE + '\n') or 2
    first = args[0] if args else None
    if first == '--mcp': from . import environment; from .mcp import serve; environment.FIXTURES = fixtures; serve(layout or 'chat', fetch_report); return 0
    import _signal; _signal.signal(_signal.SIGPIPE, _signal.SIG_DFL)
    if first == '--version' and layout is None: from .constants import VERSION; return _write(1, f'Agent Quota {VERSION}' + (' [offline]' if fixtures else '') + '\n') or 0
    if first in ('--help', '-h'): return (_write(2, USAGE + '\n') or 2) if layout is not None else (_write(1, USAGE + '\n') or 0)
    from . import environment; from .report import is_language_preference, render_report, use_english
    if first is None or is_language_preference(first):
        environment.FIXTURES = fixtures
        return _write(1, render_report(fetch_report(), use_english(first), layout or ('monospace' if os.isatty(1) else 'chat')) + '\n') or 0
    return _write(2, USAGE + '\n') or 2
