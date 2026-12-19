"""Agent Quota · Hermes adapter: runs the bundled Python program; no model tools or network clients."""
from contextlib import suppress
import ctypes, os, re, shutil, stat, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PROGRAM = ROOT / 'agent-quota'
_WS = ' \t\n\r\x0b\x0c\x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000'
_VALIDATE_PROBE, _CF = 'hermes_validate_probe_plugin', None
_ALLOWED_ENV = {"HOME", "USER", "LOGNAME", "TMPDIR", "LANG", "LC_ALL", "LC_MESSAGES", "LANGUAGE", "LC_CTYPE",
                "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "CODEX_HOME", "CLAUDE_CONFIG_DIR", "PATH", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY"}
# Swift builds before 3.0 kept binaries named by a SHA-256 and a module cache in the same folder.
_SWIFT_BINARY = re.compile('[0-9a-f]{64}')


def _macos_preferred_language():
    global _CF
    try:
        if _CF is None:
            cf, vp, lg = ctypes.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation'), ctypes.c_void_p, ctypes.c_long
            for fn, at, rt in ((cf.CFLocaleCopyPreferredLanguages, [], vp), (cf.CFArrayGetCount, [vp], lg), (cf.CFArrayGetValueAtIndex, [vp, lg], vp),
                               (cf.CFStringGetCString, [vp, ctypes.c_char_p, lg, ctypes.c_uint32], ctypes.c_bool), (cf.CFRelease, [vp], None)):
                fn.argtypes, fn.restype = at, rt
            _CF = cf
        arr = _CF.CFLocaleCopyPreferredLanguages()
        if arr:
            try:
                if _CF.CFArrayGetCount(arr) >= 1:
                    buf = ctypes.create_string_buffer(64)
                    if _CF.CFStringGetCString(_CF.CFArrayGetValueAtIndex(arr, 0), buf, 64, 0x08000100): return buf.value.decode('utf-8', 'ignore')
            finally: _CF.CFRelease(arr)
    except (OSError, AttributeError, ValueError): pass
    return None


def _language(preference, environ=None):
    environ = os.environ if environ is None else environ
    def choices():
        yield preference
        for k in ('LC_ALL', 'LC_MESSAGES', 'LANGUAGE', 'LANG'): yield environ.get(k)
        if sys.platform == 'darwin': yield _macos_preferred_language()
    for choice in choices():
        code = re.split(r'[_\-.@:]', str(choice or '').strip(_WS).lower(), maxsplit=1)[0]
        if re.fullmatch('[a-z]{2,3}', code) and code not in ('und', 'utf'): return 'zh' if code in ('zh', 'zho', 'cmn', 'yue') else 'en'
    return 'en'


def _owned(info): return info.st_uid == os.getuid() and not (info.st_mode & 0o022)


def query_timeout():
    """QUERY_TIMEOUT from agent_quota/constants.py, a file of plain assignments read without importing the package."""
    names = {}
    exec(compile((ROOT / 'agent_quota' / 'constants.py').read_bytes(), 'constants.py', 'exec'), {}, names)
    return float(names['QUERY_TIMEOUT'])


def _python():
    """The running interpreter: Hermes's own Python, or /usr/bin/python3 in the Claude Code hook."""
    exe = sys.executable or ''
    return exe if os.path.isabs(exe) and os.path.basename(exe).startswith('python') and os.access(exe, os.X_OK) else '/usr/bin/python3'


def _private_folder(folder):
    """`folder`, created with mode 700 if missing, when it and its parent are real folders only this user can write."""
    if folder is None: return None
    try:
        for f in (folder.parent, folder):
            with suppress(FileExistsError): f.mkdir(mode=0o700)
            info = f.lstat()
            if not stat.S_ISDIR(info.st_mode) or not _owned(info): return None
    except OSError: return None
    return folder


def remove_swift_cache(cache):
    """Deletes what Swift builds before 3.0 left in this cache folder (about 100 MB). Best effort."""
    try: entries = list(os.scandir(cache))
    except OSError: return
    for entry in entries:
        with suppress(OSError):
            info = entry.stat(follow_symlinks=False)
            if info.st_uid != os.getuid(): continue
            if entry.name == 'swift-modules' and stat.S_ISDIR(info.st_mode): shutil.rmtree(entry.path)
            elif _SWIFT_BINARY.fullmatch(entry.name) and stat.S_ISREG(info.st_mode): os.unlink(entry.path)


def run_report(cache, args, *, chinese):
    """Runs agent-quota with `args` and returns its report, or a short message when it cannot run.

    Compiled bytecode goes to `cache`/pycache when that folder is private; otherwise nothing is written.
    """
    if sys.platform != "darwin": return "Agent Quota 需要 macOS。" if chinese else "Agent Quota requires macOS."
    env = {k: v for k, v in os.environ.items() if k.upper() in _ALLOWED_ENV}
    folder = _private_folder(cache)
    pycache = _private_folder(folder / 'pycache') if folder else None
    flags = ['-X', f'pycache_prefix={pycache}'] if pycache else ['-B']
    try:
        proc = subprocess.run([_python(), '-I', '-X', 'utf8', *flags, str(PROGRAM), *args], env=env, cwd=ROOT, stdin=subprocess.DEVNULL,
                              capture_output=True, encoding='utf-8', errors='replace', timeout=query_timeout() + 15)
    except subprocess.TimeoutExpired: return "Agent Quota 超时，请稍后重试。" if chinese else "Agent Quota timed out. Try again later."
    except (OSError, ValueError, KeyError, SyntaxError): proc = None
    report = proc.stdout.strip() if proc is not None and proc.returncode == 0 else ''
    if report:
        if folder: remove_swift_cache(folder)
        return report
    detail = (proc.stderr.strip().splitlines() or [''])[-1][:200] if proc is not None else ''
    message = "Agent Quota 无法运行，请确认这台 Mac 是 macOS 14 或更高版本。" if chinese else "Agent Quota could not run. Check that this Mac runs macOS 14 or later."
    return message + (f"\n{detail}" if detail else '')


def quota(raw_args=""):
    from hermes_cli.config import load_config
    lang = _language((load_config().get("display") or {}).get("language")); zh = lang == 'zh'
    cache = None
    if sys.platform == "darwin":
        from hermes_constants import get_hermes_home
        cache = Path(get_hermes_home()) / "cache" / "agent-quota"
    return run_report(cache, [lang], chinese=zh)


def register(ctx):
    from hermes_cli.config import load_config; from hermes_constants import get_hermes_home; import logging
    home = Path(get_hermes_home())
    if any(str(n).lower().lstrip("/") == "acc" for n in (load_config().get("quick_commands") or {})) or os.path.lexists(home / "plugins" / "hermes-acc"):
        logging.getLogger(__name__).warning("Agent Quota: /acc or legacy installation detected; skipping registration. No migration performed."); return
    ctx.register_command("acc", quota, description="Agent Quota · 剩余额度 / Remaining quota")
