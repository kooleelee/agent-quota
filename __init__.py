"""Agent Quota · Hermes adapter: no model tools or network clients."""
from contextlib import contextmanager, suppress
import ctypes, hashlib, os, re, stat, subprocess, sys, tempfile, threading, time
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

_WS = ' \t\n\r\x0b\x0c\x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000'
_BUILD_WAIT, _VALIDATE_PROBE, _BUILD_CACHE, _DIGEST_CACHE, _CF = 30, 'hermes_validate_probe_plugin', {}, {}, None
_ALLOWED_ENV = {"HOME", "USER", "LOGNAME", "TMPDIR", "LANG", "LC_ALL", "LC_MESSAGES", "LANGUAGE", "LC_CTYPE",
                "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "CODEX_HOME", "CLAUDE_CONFIG_DIR", "PATH", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY"}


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


def _binary(path):
    try: info = path.lstat()
    except FileNotFoundError: return None
    if not (stat.S_ISREG(info.st_mode) and _owned(info) and info.st_nlink == 1 and info.st_mode & 0o100): raise OSError('Unsafe cache entry')
    return info


class _CacheBusy(TimeoutError): pass
class _CacheFolderError(OSError): pass


@contextmanager
def _locked(cache, exclusive, wait):
    import fcntl
    for folder in (cache.parent, cache):
        try: folder.mkdir(mode=0o700, exist_ok=True); info = folder.lstat()
        except OSError as e: raise _CacheFolderError(str(folder)) from e
        if not stat.S_ISDIR(info.st_mode) or not _owned(info): raise _CacheFolderError(str(folder))
    try:
        fd = os.open(cache, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW); finfo = os.fstat(fd)
        if not stat.S_ISDIR(finfo.st_mode) or not _owned(finfo): os.close(fd); raise _CacheFolderError(str(cache))
    except _CacheFolderError: raise
    except OSError as e: raise _CacheFolderError(str(cache)) from e
    try:
        mode, deadline = (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH), time.monotonic() + wait
        while True:
            try: fcntl.flock(fd, mode | fcntl.LOCK_NB); break
            except BlockingIOError:
                if time.monotonic() >= deadline: raise _CacheBusy('Cache busy')
                time.sleep(0.02)
        yield
    finally: os.close(fd)


def _prune(current):
    with suppress(OSError), _locked(current.parent, exclusive=True, wait=0):
        if not _binary(current): return
        cands = []
        for entry in current.parent.iterdir():
            if entry != current and re.fullmatch('[0-9a-f]{64}', entry.name):
                with suppress(OSError):
                    info = _binary(entry)
                    if info: cands.append((info.st_mtime_ns, entry, info))
        for _, entry, info in sorted(cands, reverse=True)[1:]:
            with suppress(OSError):
                if os.path.samestat(info, entry.lstat()): entry.unlink()


class _BuildLoader(SourceFileLoader):
    def __init__(self, path, source=None): super().__init__('_agent_quota_build_support', str(path)); self.source = path.read_bytes() if source is None else source
    def get_code(self, fullname): return self.source_to_code(self.source, self.path)
    def load_private(self):
        spec = spec_from_file_location(self.name, self.path, loader=self)
        if spec is None: raise OSError('Cannot load build helper')
        mod = module_from_spec(spec); self.exec_module(mod); return mod


def _load():
    helper = Path(__file__).resolve().parent / 'build_support.py'
    src = helper.read_bytes(); src_hash = hashlib.sha256(src).digest(); ck = (str(helper), src_hash)
    build = _BUILD_CACHE.get(ck)
    if build is None:
        build = _BuildLoader(helper, src).load_private()
        if len(_BUILD_CACHE) >= 8: _BUILD_CACHE.clear()
        _BUILD_CACHE[ck] = build
    now_ns = time.time_ns()
    st_sig = tuple((str(p), s.st_ino, s.st_mtime_ns, s.st_size) for p in build.SOURCES for s in (p.stat(),))
    fresh, dk = all(now_ns - item[2] > 2_000_000_000 for item in st_sig), (ck, st_sig)
    digest = _DIGEST_CACHE.get(dk) if fresh else None
    if digest is None:
        digest = hashlib.sha256(b''.join([hashlib.sha256(build.MANIFEST).digest(), src_hash, *(hashlib.sha256(p.read_bytes()).digest() for p in build.SOURCES)])).hexdigest()
        if fresh:
            if len(_DIGEST_CACHE) >= 8: _DIGEST_CACHE.clear()
            _DIGEST_CACHE[dk] = digest
    return build, digest


def is_built(cache):
    try: return sys.platform == 'darwin' and bool(_binary(Path(cache) / _load()[1]))
    except (OSError, ValueError): return False


def prebuild(cache):
    if sys.platform != 'darwin' or is_built(cache): return None
    try: proc = subprocess.Popen([sys.executable, '-I', '-B', str(Path(__file__).resolve()), '--prebuild', str(cache)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=Path(__file__).resolve().parent, start_new_session=True)
    except (OSError, ValueError): return None
    threading.Thread(target=proc.wait, daemon=True).start(); return proc


def _wait_for_build(cache, wait=None):
    proc = prebuild(cache)
    if proc is None: return True
    limit = _BUILD_WAIT if wait is None else wait
    if hasattr(proc, 'wait'):
        try: proc.wait(timeout=limit); return True
        except subprocess.TimeoutExpired: return False
    deadline = time.monotonic() + limit
    while proc.poll() is None:
        if time.monotonic() >= deadline: return False
        time.sleep(0.05)
    return True


def quota(raw_args=""):
    from hermes_cli.config import load_config
    lang = _language((load_config().get("display") or {}).get("language")); zh = lang == 'zh'
    if sys.platform != "darwin": return run_cached(None, [lang], chinese=zh)
    from hermes_constants import get_hermes_home
    cache = Path(get_hermes_home()) / "cache" / "agent-quota"
    if not _wait_for_build(cache): return "Agent Quota 正在编译，安装或更新后只需一次（首次约 2–3 分钟）。请稍后再发 /acc。" if zh else "Agent Quota is compiling, once per install or update (2–3 minutes the first time). Send /acc again in a minute or two."
    return run_cached(cache, [lang], chinese=zh)


def run_cached(cache, args, *, chinese, build_timeout=None):
    if sys.platform != "darwin": return "Agent Quota 需要 macOS 和 Swift 6。" if chinese else "Agent Quota requires macOS and Swift 6."
    root = Path(__file__).resolve().parent
    try:
        env = {k: v for k, v in os.environ.items() if k.upper() in _ALLOWED_ENV}
        build, key = _load(); binary = cache / key; timeout = build.BUILD_TIMEOUT if build_timeout is None else build_timeout; wait = timeout + 5
        for _ in range(3):
            with _locked(cache, exclusive=False, wait=wait):
                if _binary(binary):
                    if args is None: return ''
                    result = subprocess.run([binary, *args], env=env, cwd=root, capture_output=True, text=True, timeout=build.QUERY_TIMEOUT, check=True).stdout.strip()
                    if result:
                        with suppress(OSError): os.utime(binary, follow_symlinks=False)
                    break
            with _locked(cache, exclusive=True, wait=wait):
                if not _binary(binary):
                    with tempfile.TemporaryDirectory(dir=cache) as tmp:
                        target = Path(tmp) / "agent-quota"; build.compile_swift(target, cache, capture_output=True, timeout=timeout); os.utime(target, (0, 0)); os.replace(target, binary)
        else: raise OSError('Cache changed during build')
        if result: _prune(binary)
        return result
    except _CacheBusy: return "Agent Quota 正忙，多半是安装或更新后正在编译，请过 1 分钟再试。" if chinese else "Agent Quota is busy, most likely compiling after an install or update. Try again in a minute."
    except _CacheFolderError as e:
        folder = e.args[0] if e.args else ''
        return f"Agent Quota 无法使用缓存目录 {folder}：该目录须归当前用户所有，且其他用户不可写。" if chinese else f"Agent Quota cannot use its cache folder {folder}: it must be a folder you own that others cannot write."
    except subprocess.TimeoutExpired: return "Agent Quota 超时，请稍后重试。" if chinese else "Agent Quota timed out. Try again later."
    except (OSError, ValueError, subprocess.CalledProcessError):
        return "Agent Quota 无法编译或运行，请在这台 Mac 上检查 macOS 14+ 和 Swift 6 工具链（xcode-select --install）。" if chinese else "Agent Quota could not build or run. On this Mac, check macOS 14+ and the Swift 6 toolchain (xcode-select --install)."


def register(ctx):
    from hermes_cli.config import load_config; from hermes_constants import get_hermes_home; import logging
    home = Path(get_hermes_home())
    if any(str(n).lower().lstrip("/") == "acc" for n in (load_config().get("quick_commands") or {})) or os.path.lexists(home / "plugins" / "hermes-acc"):
        logging.getLogger(__name__).warning("Agent Quota: /acc or legacy installation detected; skipping registration. No migration performed."); return
    ctx.register_command("acc", quota, description="Agent Quota · 剩余额度 / Remaining quota")
    if getattr(ctx, 'plugin_id', None) != _VALIDATE_PROBE: prebuild(home / "cache" / "agent-quota")


if __name__ == '__main__' and sys.argv[1:2] == ['--prebuild'] and len(sys.argv) == 3:
    with suppress(OSError, ValueError): run_cached(Path(sys.argv[2]), None, chinese=False, build_timeout=_load()[0].PREBUILD_TIMEOUT)
