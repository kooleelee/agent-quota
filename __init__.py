"""Agent Quota · Hermes adapter: no model tools, network clients or background jobs."""
from contextlib import contextmanager, suppress
import hashlib
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_file_location
import stat
import time
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile


def _language(preference, environ=None):
    """Mirror Format.swift, including neutral locales and the first macOS preference."""
    environ = os.environ if environ is None else environ

    def choices():
        yield preference
        for key in ('LC_ALL', 'LC_MESSAGES', 'LANGUAGE', 'LANG'):
            yield environ.get(key)
        if sys.platform == 'darwin':
            try:
                result = subprocess.run(['/usr/bin/defaults', 'read', '-g', 'AppleLanguages'],
                                        capture_output=True, text=True, timeout=2, check=True)
                first = result.stdout.strip().lstrip('(').strip().split(',', 1)[0]
                yield first.rstrip(')').strip().strip('"')
            except (OSError, subprocess.SubprocessError, UnicodeError):
                pass

    for choice in choices():
        code = re.split(r'[_\-.@:]', str(choice or '').strip().lower(), maxsplit=1)[0]
        if re.fullmatch('[a-z]{2,3}', code) and code != 'und':
            return 'zh' if code in ('zh', 'zho', 'cmn', 'yue') else 'en'
    return 'en'


def _owned(info):
    return info.st_uid == os.getuid() and not info.st_mode & 0o022


def _binary(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not (stat.S_ISREG(info.st_mode) and _owned(info) and info.st_nlink == 1 and info.st_mode & 0o100):
        raise OSError('Unsafe cache entry')
    return info


class _CacheBusy(TimeoutError):
    pass


class _CacheFolderError(OSError):
    """The cache folder is missing, linked, not ours or writable by others: not a Swift problem."""


@contextmanager
def _locked(cache, exclusive, wait):
    import fcntl
    for folder in (cache.parent, cache):
        try:
            folder.mkdir(mode=0o700, exist_ok=True)
            info = folder.lstat()
        except OSError as error:
            raise _CacheFolderError(str(folder)) from error
        if not stat.S_ISDIR(info.st_mode) or not _owned(info):
            raise _CacheFolderError(str(folder))
    fd = os.open(cache, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(fd, mode | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise _CacheBusy('Cache busy')
                time.sleep(0.05)
        yield
    finally:
        os.close(fd)


def _prune(current):
    # Never wait for another query just to prune. Ignore unknown files and links.
    with suppress(OSError), _locked(current.parent, exclusive=True, wait=0):
        if not _binary(current):
            return
        candidates = []
        for entry in current.parent.iterdir():
            if entry != current and re.fullmatch('[0-9a-f]{64}', entry.name):
                with suppress(OSError):
                    info = _binary(entry)
                    if info:
                        candidates.append((info.st_mtime_ns, entry, info))
        for _, entry, info in sorted(candidates, reverse=True)[1:]:
            with suppress(OSError):
                if os.path.samestat(info, entry.lstat()):
                    entry.unlink()


class _BuildLoader(SourceFileLoader):
    def __init__(self, path):
        super().__init__('_agent_quota_build_support', str(path))
        self.source = path.read_bytes()

    def get_code(self, fullname):
        # Compile the exact bytes in the cache key, never a timestamp-matched pyc.
        return self.source_to_code(self.source, self.path)

    def load_private(self):
        spec = spec_from_file_location(self.name, self.path, loader=self)
        if spec is None:
            raise OSError('Cannot load build helper')
        build = module_from_spec(spec)
        self.exec_module(build)
        return build


def quota(raw_args=""):
    from hermes_cli.config import load_config
    lang = _language((load_config().get("display") or {}).get("language"))
    if sys.platform != "darwin":
        return run_cached(None, [lang], chinese=lang == 'zh')
    from hermes_constants import get_hermes_home
    return run_cached(Path(get_hermes_home()) / "cache" / "agent-quota", [lang], chinese=lang == 'zh')


def run_cached(cache, args, *, chinese):
    """Build these sources once per cache, then run one query. Shared by Hermes and the Claude Code hook."""
    if sys.platform != "darwin":
        return "Agent Quota requires macOS and Swift 6." if not chinese else "Agent Quota 需要 macOS 和 Swift 6。"
    root = Path(__file__).resolve().parent

    try:
        allowed = {"HOME", "USER", "LOGNAME", "TMPDIR", "LANG", "LC_ALL", "LC_MESSAGES", "LANGUAGE", "LC_CTYPE",
                   "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "CODEX_HOME", "CLAUDE_CONFIG_DIR", "PATH", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY"}
        env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
        loader = _BuildLoader(root/'build_support.py')
        build = loader.load_private()
        digests = [hashlib.sha256(build.MANIFEST).digest(), hashlib.sha256(loader.source).digest()]
        digests.extend(hashlib.sha256(p.read_bytes()).digest() for p in build.SOURCES)
        key = hashlib.sha256(b''.join(digests)).hexdigest()
        binary = cache / key
        lock_wait = build.BUILD_TIMEOUT + 5
        # Readers share a lock throughout execution. Builders recheck under the writer lock.
        for _ in range(3):
            with _locked(cache, exclusive=False, wait=lock_wait):
                if _binary(binary):
                    result = subprocess.run([binary, *args], env=env, cwd=root, capture_output=True, text=True,
                                            timeout=build.QUERY_TIMEOUT, check=True).stdout.strip()
                    if result:
                        with suppress(OSError):
                            os.utime(binary, follow_symlinks=False)
                    break
            with _locked(cache, exclusive=True, wait=lock_wait):
                if not _binary(binary):
                    with tempfile.TemporaryDirectory(dir=cache) as temp:
                        target = Path(temp) / "agent-quota"
                        build.compile_swift(target, cache, capture_output=True)
                        # An untried build must not displace a known-good rollback binary.
                        os.utime(target, (0, 0))
                        os.replace(target, binary)
        else:
            raise OSError('Cache changed during build')
        if result:
            _prune(binary)
        return result
    except _CacheBusy:
        return "Agent Quota is busy. Try again later." if not chinese else "Agent Quota 正忙，请稍后重试。"
    except _CacheFolderError as error:
        folder = error.args[0] if error.args else ''
        return (f"Agent Quota cannot use its cache folder {folder}: it must be a folder you own that others cannot write."
                if not chinese else f"Agent Quota 无法使用缓存目录 {folder}：该目录须归当前用户所有，且其他用户不可写。")
    except subprocess.TimeoutExpired:
        return "Agent Quota timed out. Try again later." if not chinese else "Agent Quota 超时，请稍后重试。"
    except (OSError, ValueError, subprocess.CalledProcessError):
        return ("Agent Quota could not build or run. On this Mac, check macOS 14+ and the Swift 6 toolchain (xcode-select --install)."
                if not chinese else "Agent Quota 无法编译或运行，请在这台 Mac 上检查 macOS 14+ 和 Swift 6 工具链（xcode-select --install）。")


def register(ctx):
    from hermes_cli.config import load_config
    from hermes_constants import get_hermes_home
    import logging
    existing = load_config().get("quick_commands") or {}
    if any(str(name).lower().lstrip("/") == "acc" for name in existing) or (Path(get_hermes_home()) / "plugins" / "hermes-acc").exists():
        logging.getLogger(__name__).warning("Agent Quota: /acc or legacy installation detected; skipping registration. No migration performed.")
        return
    ctx.register_command("acc", quota, description="Agent Quota · 剩余额度 / Remaining quota")
