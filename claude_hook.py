"""Agent Quota · Claude Code /acc: single-process UserPromptExpansion hook (zero model call / tokens)."""
import json, os, stat, sys

ROOT = os.path.dirname(os.path.realpath(__file__))
COMMANDS = ('agent-quota:acc', 'acc')
_HEX = frozenset('0123456789abcdef')


def parse(raw): return raw is None or (isinstance(raw, str) and not raw.strip())

def block(text):
    return json.dumps({'decision': 'block', 'reason': text, 'hookSpecificOutput': {'hookEventName': 'UserPromptExpansion', 'suppressOriginalPrompt': True}}, ensure_ascii=False)

def _private_folder(folder):
    if not folder: return None
    try:
        for p in (os.path.dirname(folder), folder):
            try: os.mkdir(p, 0o700)
            except FileExistsError: pass
            info = os.lstat(p)
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or (info.st_mode & 0o022): return None
    except OSError: return None
    return folder

def _configure_cache(data):
    if not data or not os.path.isabs(data): return None
    cache = _private_folder(os.path.join(data, 'cache'))
    pycache = _private_folder(os.path.join(cache, 'pycache')) if cache else None
    if pycache:
        sys.pycache_prefix = pycache
        sys.dont_write_bytecode = False
    return cache

def _remove_swift_cache(cache):
    try: entries = list(os.scandir(cache))
    except OSError: return
    for e in entries:
        try:
            info = e.stat(follow_symlinks=False)
            if info.st_uid != os.getuid(): continue
            if e.name == 'swift-modules' and stat.S_ISDIR(info.st_mode): import shutil; shutil.rmtree(e.path)
            elif len(e.name) == 64 and all(c in _HEX for c in e.name) and stat.S_ISREG(info.st_mode): os.unlink(e.path)
        except OSError: pass

def _ensure_root():
    if ROOT not in sys.path: sys.path.insert(0, ROOT)

def _use_english(environ):
    _ensure_root()
    from agent_quota.report import use_english
    return use_english(None, environ, None if sys.platform == 'darwin' else [])

def run_report(cache, layout, *, english, fetch=None):
    if sys.platform != 'darwin': return 'Agent Quota requires macOS.' if english else 'Agent Quota 需要 macOS。'
    _ensure_root()
    from agent_quota.constants import QUERY_TIMEOUT
    from agent_quota.report import render_report
    if fetch is None: from agent_quota.cli import fetch_report; fetch = fetch_report
    import threading
    result, failed = [], []
    def worker():
        try: result.append(fetch())
        except Exception as exc: failed.append(exc)
    t = threading.Thread(target=worker, daemon=True); t.start(); t.join(QUERY_TIMEOUT + 15)
    if t.is_alive(): return 'Agent Quota timed out. Try again later.' if english else 'Agent Quota 超时，请稍后重试。'
    if failed or not result: return 'Agent Quota could not run. Check that this Mac runs macOS 14 or later.' if english else 'Agent Quota 无法运行，请确认这台 Mac 是 macOS 14 或更高版本。'
    report = render_report(result[0], english, layout)
    if cache: _remove_swift_cache(cache)
    return report

def answer(event, data, environ, fetch=None):
    if not isinstance(event, dict) or event.get('hook_event_name') != 'UserPromptExpansion' or event.get('command_name') not in COMMANDS: return ''
    if not parse(event.get('command_args')):
        english = _use_english(environ)
        return block('Usage: /acc' if english else '用法：/acc')
    cache = _configure_cache(data)
    english = _use_english(environ)
    layout = 'monospace' if environ.get('CLAUDE_CODE_ENTRYPOINT') == 'cli' else 'chat'
    return block(run_report(cache, layout, english=english, fetch=fetch) or ('Agent Quota returned no output.' if english else 'Agent Quota 没有返回结果。'))

def main():
    try: event = json.load(sys.stdin)
    except (ValueError, RecursionError): event = None
    try: output = answer(event, (sys.argv[1] if len(sys.argv) > 1 else '') or os.environ.get('CLAUDE_PLUGIN_DATA', ''), os.environ)
    except Exception: output = block('Agent Quota could not run. / Agent Quota 无法运行。')
    if output: print(output)

if __name__ == '__main__': main()
