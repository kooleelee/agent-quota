"""Agent Quota · Hermes adapter: runs the bundled Python program; no model tools or network clients."""
import os, re, stat, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PROGRAM = ROOT / 'agent-quota'
_WS = ' \t\n\r\x0b\x0c\x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000'
_LANG_CODE, _SWIFT_BINARY = re.compile(rb'([A-Za-z]{2,3})(?:[_\-.@:].*)?', re.S), re.compile('[0-9a-f]{64}')
_ALLOWED_ENV = frozenset({'HOME', 'USER', 'LOGNAME', 'TMPDIR', 'LANG', 'LC_ALL', 'LC_MESSAGES', 'LANGUAGE', 'LC_CTYPE', 'XDG_CONFIG_HOME',
                          'XDG_DATA_HOME', 'XDG_CACHE_HOME', 'CODEX_HOME', 'CLAUDE_CONFIG_DIR', 'PATH', 'HTTPS_PROXY', 'HTTP_PROXY', 'NO_PROXY'})
_QUERY_TIMEOUT = None


def _macos_preferred_language():
    if str(ROOT) not in sys.path: sys.path.append(str(ROOT))
    from agent_quota.macos import preferred_languages
    return langs[0] if (langs := preferred_languages()) else None

def _language(preference, environ=None):
    env = os.environ if environ is None else environ
    choices = (preference, *(env.get(k) for k in ('LC_ALL', 'LC_MESSAGES', 'LANGUAGE', 'LANG')))
    for i in range(6):
        raw = _macos_preferred_language() if (i == 5 and sys.platform == 'darwin') else (choices[i] if i < 5 else None)
        if isinstance(raw, str) and raw and (m := _LANG_CODE.fullmatch(raw.strip(_WS).encode('utf-8', 'replace'))) and (code := m.group(1).lower()) not in (b'und', b'utf'):
            return 'zh' if code in (b'zh', b'zho', b'cmn', b'yue') else 'en'
    return 'en'

def query_timeout():
    global _QUERY_TIMEOUT
    if _QUERY_TIMEOUT is None:
        names = {}; exec(compile((ROOT / 'agent_quota' / 'constants.py').read_bytes(), 'constants.py', 'exec'), {}, names)
        _QUERY_TIMEOUT = float(names['QUERY_TIMEOUT'])
    return _QUERY_TIMEOUT

def _python():
    exe = sys.executable or ''
    return exe if os.path.isabs(exe) and os.path.basename(exe).startswith('python') and os.access(exe, os.X_OK) else '/usr/bin/python3'

def _private_folder(folder):
    if folder is None: return None
    try:
        for f in (folder.parent, folder):
            try: f.mkdir(mode=0o700)
            except FileExistsError: pass
            if not stat.S_ISDIR((info := f.lstat()).st_mode) or info.st_uid != os.getuid() or (info.st_mode & 0o022): return None
    except OSError: return None
    return folder

def remove_swift_cache(cache):
    try: entries = list(os.scandir(cache))
    except OSError: return
    for e in entries:
        try:
            if (info := e.stat(follow_symlinks=False)).st_uid != os.getuid(): continue
            if e.name == 'swift-modules' and stat.S_ISDIR(info.st_mode): import shutil; shutil.rmtree(e.path)
            elif _SWIFT_BINARY.fullmatch(e.name) and stat.S_ISREG(info.st_mode): os.unlink(e.path)
        except OSError: pass

def run_report(cache, args, *, chinese):
    if sys.platform != 'darwin': return 'Agent Quota 需要 macOS。' if chinese else 'Agent Quota requires macOS.'
    env = {k: v for k, v in os.environ.items() if k.upper() in _ALLOWED_ENV}
    folder = _private_folder(cache); pycache = _private_folder(folder / 'pycache') if folder else None
    try:
        proc = subprocess.run([_python(), '-I', '-X', 'utf8', *(['-X', f'pycache_prefix={pycache}'] if pycache else ['-B']), str(PROGRAM), *args],
                              env=env, cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True, encoding='utf-8', errors='replace', timeout=query_timeout() + 15)
    except subprocess.TimeoutExpired: return 'Agent Quota 超时，请稍后重试。' if chinese else 'Agent Quota timed out. Try again later.'
    except (OSError, ValueError, KeyError, SyntaxError): proc = None
    if (report := proc.stdout.strip() if proc is not None and proc.returncode == 0 else ''):
        if folder: remove_swift_cache(folder)
        return report
    detail = (proc.stderr.strip().splitlines() or [''])[-1][:200] if proc is not None else ''
    return ('Agent Quota 无法运行，请确认这台 Mac 是 macOS 14 或更高版本。' if chinese else 'Agent Quota could not run. Check that this Mac runs macOS 14 or later.') + (f'\n{detail}' if detail else '')

def quota(raw_args=''):
    from hermes_cli.config import load_config
    lang = _language((load_config().get('display') or {}).get('language'))
    if raw_args is not None and (not isinstance(raw_args, str) or raw_args.strip()): return '用法：/acc' if lang == 'zh' else 'Usage: /acc'
    return run_report(Path(__import__('hermes_constants').get_hermes_home()) / 'cache' / 'agent-quota' if sys.platform == 'darwin' else None, [lang], chinese=lang == 'zh')

def register(ctx):
    import logging; from hermes_cli.config import load_config; from hermes_constants import get_hermes_home
    if any(str(n).lower().lstrip('/') == 'acc' for n in (load_config().get('quick_commands') or {})) or os.path.lexists(Path(get_hermes_home()) / 'plugins' / 'hermes-acc'):
        logging.getLogger(__name__).warning('Agent Quota: /acc or legacy installation detected; skipping registration. No migration performed.'); return
    ctx.register_command('acc', quota, description='Agent Quota · 剩余额度 / Remaining quota')
