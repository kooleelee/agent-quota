"""Port of the 2.x Swift Tests/reference/Core/CLIEnvironment.swift: safe CLI discovery and the child-process environment.

Paths are walked one component at a time with lstat, the way `resolveAndValidate` does, so the
spelling that reaches the child (its PATH and the executable path) is the same in both versions.
"""
import functools
import os
import pwd
import socket
import stat
import sys
import threading
import time

from .models import INVALID_CONFIGURATION, ProviderError, is_alpha, is_digit, trim_range
from .text import swift_lower

# Offline fixtures: CLIs are looked up next to the launcher and temporary folders are allowed.
# Only the test launcher turns this on (Tests/test_parity.py); no variable or argument can.
FIXTURES = False

SYSTEM_SAFE_PATHS = ('/usr/bin', '/bin', '/usr/sbin', '/sbin')
ALLOWED_ENVIRONMENT_KEYS = ('HOME', 'USER', 'LOGNAME', 'TMPDIR', 'LANG', 'LC_ALL', 'LC_CTYPE', 'XDG_CONFIG_HOME',
                            'XDG_DATA_HOME', 'XDG_CACHE_HOME', 'HTTP_PROXY', 'HTTPS_PROXY', 'NO_PROXY',
                            'http_proxy', 'https_proxy', 'no_proxy')
PROXY_ENVIRONMENT_KEYS = ('HTTP_PROXY', 'HTTPS_PROXY', 'http_proxy', 'https_proxy')
_TEMP_ROOTS = ('/tmp', '/private/tmp', '/var/tmp', '/private/var/tmp')


class ResolvedExecutable:
    __slots__ = ('executable_path', 'extra_safe_path_dirs')

    def __init__(self, executable_path, extra_safe_path_dirs):
        self.executable_path = executable_path
        self.extra_safe_path_dirs = extra_safe_path_dirs


def _repair(text):
    """Swift decodes C strings with U+FFFD for invalid UTF-8; Python keeps them as surrogate escapes."""
    try:
        text.encode('utf-8')
        return text
    except UnicodeEncodeError:
        return text.encode('utf-8', 'surrogateescape').decode('utf-8', 'replace')


@functools.lru_cache(maxsize=None)
def home_directory():
    """NSHomeDirectory(): the account's home folder; $HOME is ignored."""
    try:
        return pwd.getpwuid(os.getuid()).pw_dir
    except KeyError:
        return '/'


@functools.lru_cache(maxsize=None)
def temporary_directory():
    """NSTemporaryDirectory(): the per-user folder from confstr; $TMPDIR is ignored."""
    try:
        return os.confstr(65537) or '/tmp/'  # _CS_DARWIN_USER_TEMP_DIR
    except (OSError, ValueError):
        return '/tmp/'


def trusted_tool_paths():
    home = home_directory()
    return ['/opt/homebrew/bin', '/usr/local/bin', home + '/.local/bin', home + '/.cargo/bin',
            home + '/.npm-global/bin', home + '/.volta/bin', home + '/.asdf/shims', home + '/.local/share/mise/shims',
            home + '/Library/pnpm', home + '/.bun/bin', '/Applications/Antigravity.app/Contents/Resources/app/bin']


def legacy_fallback_paths():
    return [home_directory() + '/.claude/local']


def _version_manager_roots():
    home = home_directory()
    return [(home + '/.nvm/versions/node', 'bin'),
            (home + '/Library/Application Support/fnm/node-versions', 'installation/bin'),
            (home + '/.local/share/fnm/node-versions', 'installation/bin')]


# Python's locale coercion (PEP 538): with LC_ALL unset or empty and the C locale (no LANG, LANG=C or an
# unknown locale), the interpreter sets LC_CTYPE to the first of these that works before any of our
# code runs. Swift never changes its environment, so the CLIs must not see that value either.
_COERCED_LC_CTYPE = ('C.UTF-8', 'C.utf8', 'UTF-8')
_source = None


def source_environment():
    """ProcessInfo.processInfo.environment: os.environ with LC_CTYPE as the process received it."""
    global _source
    if _source is None:
        env = {_repair(key): _repair(value) for key, value in os.environ.items()}
        if not env.get('LC_ALL') and env.get('LC_CTYPE') in _COERCED_LC_CTYPE:
            from .macos import exec_environment
            original = exec_environment()
            if original is not None:
                if 'LC_CTYPE' in original:
                    env['LC_CTYPE'] = _repair(original['LC_CTYPE'])
                else:
                    del env['LC_CTYPE']
        _source = env
    return _source


def posix_env(key):
    """getenv: the value when set and not empty."""
    return source_environment().get(key) or None


def _url_standardized_path(path):
    """URL(fileURLWithPath:).standardized.path: drops "." segments and the trailing slash and
    resolves ".." lexically, but keeps empty segments."""
    segments = []
    for segment in path[1:].split('/'):
        if segment == '.':
            continue
        if segment == '..':
            if segments:
                segments.pop()
            continue
        segments.append(segment)
    result = '/' + '/'.join(segments)
    return result[:-1] if len(result) > 1 and result.endswith('/') else result


def resolve_symlinks(path):
    """URL.resolvingSymlinksInPath().path: strips a leading /private when the path without it exists."""
    resolved = os.path.realpath(path)
    if resolved.startswith('/private/') and os.path.exists(resolved[8:]):
        return resolved[8:]
    return resolved


@functools.lru_cache(maxsize=None)
def _forbidden_temp_prefixes():
    prefixes = ['/tmp', '/private/tmp', '/var/tmp', '/private/var/tmp', '/var/folders', '/private/var/folders']
    temporary = temporary_directory()
    for raw in (_url_standardized_path(temporary), resolve_symlinks(temporary)):
        p = swift_lower(raw)
        while len(p) > 1 and p.endswith('/'):
            p = p[:-1]
        if p and p != '/' and p not in prefixes:
            prefixes.append(p)
    return tuple(prefixes)


def is_inside_forbidden_temp(resolved_path):
    lower = swift_lower(resolved_path)
    return any(lower == prefix or lower.startswith(prefix + '/') for prefix in _forbidden_temp_prefixes())


def _parent_dir(path):
    p = path
    while len(p) > 1 and p.endswith('/'):
        p = p[:-1]
    slash = p.rfind('/')
    return '/' if slash <= 0 else p[:slash]


def _is_safe_owner(info, uid, temp_root=False):
    """Owned by the user or root; not world-writable; group-writable only for wheel (0) or admin (80)."""
    return ((info.st_uid == uid or info.st_uid == 0)
            and (temp_root or (not info.st_mode & stat.S_IWOTH
                               and (not info.st_mode & stat.S_IWGRP or info.st_gid in (0, 80)))))


def _readlink(path):
    try:
        target = os.readlink(os.fsencode(path))
    except (OSError, ValueError):
        return None
    return target[:1023].decode('utf-8', 'replace')


def _resolve_and_validate(raw, allow_file, allow_temp):
    """Walk the path one component at a time with lstat, following at most 40 symlinks owned by the
    user or root. Every directory must be safely owned; the result is (path, is_file) or None."""
    if not raw.startswith('/') or '\0' in raw:
        return None
    parts = [part for part in raw.split('/') if part]
    if '..' in parts:
        return None
    uid = os.getuid()
    try:
        info = os.lstat('/')
    except OSError:
        return None
    if not stat.S_ISDIR(info.st_mode) or not _is_safe_owner(info, uid):
        return None
    resolved, queue, hops = [], parts[::-1], 0
    while queue:
        component = queue.pop()
        if component in ('', '.'):
            continue
        if component == '..':
            if resolved:
                resolved.pop()
            continue
        current = '/' + '/'.join(resolved + [component])
        if not allow_temp and is_inside_forbidden_temp(current):
            return None
        try:
            info = os.lstat(current)
        except (OSError, ValueError):
            return None
        kind = stat.S_IFMT(info.st_mode)
        if kind == stat.S_IFLNK:
            if not (info.st_uid == uid or info.st_uid == 0) or hops >= 40:
                return None
            hops += 1
            target = _readlink(current)
            if not target or '\0' in target:
                return None
            if target.startswith('/'):
                resolved = []
            queue.extend(part for part in reversed(target.split('/')) if part)
        elif kind == stat.S_IFDIR:
            temp_root = allow_temp and swift_lower(current) in _TEMP_ROOTS
            if not _is_safe_owner(info, uid, temp_root):
                return None
            resolved.append(component)
        elif not queue and allow_file and kind == stat.S_IFREG:
            return (current, True) if _is_safe_owner(info, uid) else None
        else:
            return None
    final = '/' + '/'.join(resolved)
    return None if not allow_temp and is_inside_forbidden_temp(final) else (final, False)


def safe_canonical_directory(path, allow_temp=False):
    result = _resolve_and_validate(path, False, allow_temp)
    return None if result is None or result[1] else result[0]


def _validate_exec(path, allow_temp):
    result = _resolve_and_validate(path, True, allow_temp)
    if result is None or not result[1] or not os.access(result[0], os.X_OK):
        return None
    return result[0], _parent_dir(result[0])


def resolve_with_safe_dirs(candidate):
    validated = _validate_exec(candidate, False)
    if validated is None:
        return None
    valid, parent = validated
    original, extra = _parent_dir(candidate), []
    if original != parent:
        canonical_original = safe_canonical_directory(original)
        if canonical_original is not None:
            extra.append(canonical_original)
    if parent not in extra:
        extra.append(parent)
    return ResolvedExecutable(valid, extra)


def _natural_desc(a, b):
    """naturalDesc as a cmp function: -1 when `a` sorts first (the newer version)."""
    ab, bb = a.encode('utf-8'), b.encode('utf-8')
    i = j = 0
    while i < len(ab) and j < len(bb):
        if is_digit(ab[i]) and is_digit(bb[j]):
            ia, ib = i, j
            while ia < len(ab) and is_digit(ab[ia]):
                ia += 1
            while ib < len(bb) and is_digit(bb[ib]):
                ib += 1
            sa, sb = i, j
            while sa < ia and ab[sa] == 48:
                sa += 1
            while sb < ib and bb[sb] == 48:
                sb += 1
            if ia - sa != ib - sb:
                return -1 if ia - sa > ib - sb else 1
            for k in range(ia - sa):
                if ab[sa + k] != bb[sb + k]:
                    return -1 if ab[sa + k] > bb[sb + k] else 1
            i, j = ia, ib
        else:
            ca, cb = ab[i] | 32 if 65 <= ab[i] <= 90 else ab[i], bb[j] | 32 if 65 <= bb[j] <= 90 else bb[j]
            if ca != cb:
                return -1 if ca > cb else 1
            i += 1
            j += 1
    return -1 if len(ab) > len(bb) else (1 if len(bb) > len(ab) else 0)


def _list_dir(path):
    try:
        names = os.listdir(os.fsencode(path))
    except (OSError, ValueError):
        return []
    return [name.decode('utf-8', 'replace') for name in names]


def find_executable_resolved(name):
    probed = []

    def probe(directory):
        if not directory.startswith('/') or directory in probed:
            return None
        probed.append(directory)
        candidate = '/' + name if directory == '/' else directory + '/' + name
        try:
            os.lstat(candidate)
        except (OSError, ValueError):
            return None
        if safe_canonical_directory(directory) is None:
            return None
        return resolve_with_safe_dirs(candidate)

    for directory in trusted_tool_paths() + list(SYSTEM_SAFE_PATHS):
        found = probe(directory)
        if found:
            return found
    for root, bin_dir in _version_manager_roots():
        try:
            os.lstat(root)
        except (OSError, ValueError):
            continue
        if safe_canonical_directory(root) is None:
            continue
        for entry in sorted(_list_dir(root), key=functools.cmp_to_key(_natural_desc))[:64]:
            found = probe(f'{root}/{entry}/{bin_dir}')
            if found:
                return found
    inherited = posix_env('PATH')
    if inherited is not None:
        for directory in inherited.split(':'):
            found = probe(directory) if directory else None
            if found:
                return found
    for directory in legacy_fallback_paths():
        found = probe(directory)
        if found:
            return found
    return None


def resolve_provider_executable(name):
    if FIXTURES:
        # Next to the launcher only: never fall back to host tools when a fixture is missing.
        validated = _validate_exec(_parent_dir(_repair(sys.argv[0])) + '/' + name, True)
        return None if validated is None else ResolvedExecutable(validated[0], [validated[1]])
    return find_executable_resolved(name)


_cached_base = None


def _base_path():
    """System directories, then the trusted tool directories that pass the checks (once per process)."""
    global _cached_base
    if _cached_base is None:
        trusted = [d for d in (safe_canonical_directory(p, FIXTURES) for p in trusted_tool_paths()) if d is not None]
        _cached_base = (trusted, ':'.join(list(SYSTEM_SAFE_PATHS) + [d for d in trusted if d not in SYSTEM_SAFE_PATHS]))
    return _cached_base


_proxy_lock = threading.Lock()
_proxy_cache = [-1.0, {}]


def _system_proxy():
    now = time.monotonic()
    with _proxy_lock:
        if now - _proxy_cache[0] >= 1.0 or _proxy_cache[0] < 0:
            from .macos import system_proxy_settings
            _proxy_cache[1] = system_proxy_environment(system_proxy_settings())
            _proxy_cache[0] = now
        return dict(_proxy_cache[1])


def provider_environment(provider, extra_safe_path_dirs):
    """Only allowed variables, a safe PATH and a validated configuration directory. Fail closed
    rather than query the default account by accident."""
    env = {}
    for key in ALLOWED_ENVIRONMENT_KEYS:
        value = posix_env(key)
        if value is not None:
            env[key] = value
    if not any(key in env for key in PROXY_ENVIRONMENT_KEYS):
        for key, value in _system_proxy().items():
            env.setdefault(key, value)
    env.setdefault('HOME', home_directory())
    env.setdefault('LANG', 'en_US.UTF-8')
    trusted, base = _base_path()
    if not extra_safe_path_dirs or all(d in SYSTEM_SAFE_PATHS for d in extra_safe_path_dirs):
        env['PATH'] = base
    else:
        parts = list(SYSTEM_SAFE_PATHS)
        for directory in extra_safe_path_dirs:
            canonical = safe_canonical_directory(directory, FIXTURES)
            if canonical is not None and canonical not in parts:
                parts.append(canonical)
        parts += [d for d in trusted if d not in parts]
        env['PATH'] = ':'.join(parts)
    key = provider.config_variable
    path = posix_env(key) if key else None
    if path is not None:
        directory = None
        if path.startswith('/') and not any(ord(c) < 32 or c == '\x7f' for c in path):
            directory = safe_canonical_directory(path, FIXTURES)
        try:
            info = os.stat(directory) if directory is not None else None
        except (OSError, ValueError):
            info = None
        if info is None or info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise ProviderError(INVALID_CONFIGURATION)
        env[key] = directory
    return env


def _host(raw):
    """A DNS name (labels of letters, digits and inner hyphens) or a bracketed IPv6 address."""
    b = raw.encode('utf-8', 'replace')
    s, e = trim_range(b, spaces_only=True)
    sub = b[s:e]
    if not sub:
        return None
    if len(sub) <= 253:
        label, previous, ok = 0, 46, True
        for c in sub:
            if c == 46:
                if label == 0 or previous == 45:
                    ok = False
                    break
                label = 0
            elif is_digit(c) or is_alpha(c) or c == 45:
                if label == 0 and c == 45:
                    ok = False
                    break
                label += 1
                if label > 63:
                    ok = False
                    break
            else:
                ok = False
                break
            previous = c
        if ok and label > 0 and previous != 45:
            return sub.decode('utf-8', 'replace')
    if 2 <= len(sub) <= 45 and 58 in sub and not any(c < 32 or c == 127 for c in sub):
        text = sub.decode('utf-8', 'replace')
        try:
            socket.inet_pton(socket.AF_INET6, text)
        except (OSError, ValueError, UnicodeError):
            return None
        return '[' + text + ']'
    return None


def system_proxy_environment(settings):
    """Proxy variables for the enabled HTTP and HTTPS proxies in `settings` (macos.Number values for
    numbers). Hosts and ports are validated; credentials, SOCKS and PAC are not carried over."""
    from .macos import Number

    def proxy_url(prefix):
        enable, host, port = (settings.get(prefix + name) for name in ('Enable', 'Proxy', 'Port'))
        if not isinstance(enable, Number) or enable.bool_value is not True or not isinstance(host, str):
            return None
        if not isinstance(port, Number) or port.is_bool or not 1 <= port.int_value <= 65_535:
            return None
        host = _host(host)
        return None if host is None else f'http://{host}:{port.int_value}'

    env = {}
    https = proxy_url('HTTPS')
    if https:
        env['HTTPS_PROXY'] = env['https_proxy'] = https
    http = proxy_url('HTTP')
    if http:
        env['HTTP_PROXY'] = env['http_proxy'] = http
    if not env:
        return {}
    no_proxy = ['localhost', '127.0.0.1', '::1']
    exceptions = settings.get('ExceptionsList')
    if not isinstance(exceptions, list) or not all(isinstance(entry, str) for entry in exceptions):
        exceptions = []
    for raw in exceptions[:64]:
        b = raw.encode('utf-8', 'replace')
        s, e = trim_range(b, spaces_only=True)
        if e - s >= 2 and b[s] == 42 and b[s + 1] == 46:
            s += 1
        if not 1 <= e - s <= 253:
            continue
        sub = b[s:e]
        if all(is_digit(c) or is_alpha(c) or c in (46, 45, 58, 47) for c in sub):
            entry = sub.decode('ascii')
            if entry not in no_proxy:
                no_proxy.append(entry)
    env['NO_PROXY'] = env['no_proxy'] = ','.join(no_proxy)
    return env
