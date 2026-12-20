"""Safe CLI discovery, canonical path validation, and whitelisted child environment."""
import os, pwd, re, stat, sys, threading, time
from .models import INVALID_CONFIGURATION, ProviderError

FIXTURES, SYSTEM_SAFE_PATHS = False, ('/usr/bin', '/bin', '/usr/sbin', '/sbin')
ALLOWED_ENVIRONMENT_KEYS = ('HOME', 'USER', 'LOGNAME', 'TMPDIR', 'LANG', 'LC_ALL', 'LC_CTYPE', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME',
                            'XDG_CACHE_HOME', 'HTTP_PROXY', 'HTTPS_PROXY', 'NO_PROXY', 'http_proxy', 'https_proxy', 'no_proxy')
PROXY_ENVIRONMENT_KEYS, _COERCED_LC_CTYPE = ('HTTP_PROXY', 'HTTPS_PROXY', 'http_proxy', 'https_proxy'), ('C.UTF-8', 'C.utf8', 'UTF-8')
_TEMP_ROOTS = frozenset(('/tmp', '/private/tmp', '/var/tmp', '/private/var/tmp'))
_NAT_SPLIT, _EX_RE = re.compile(r'([0-9]+)'), re.compile(r'[A-Za-z0-9.\-:/]{1,253}')
_DNS_RE = re.compile(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*')
_cache, _cache_lock, _proxy_lock, _proxy_cache, _MISS = {}, threading.RLock(), threading.Lock(), [-1.0, {}], object()
TRUSTED_CACHE_TTL, _trusted_cache = 60.0, [-1.0, None, ()]


class ResolvedExecutable:
    __slots__ = ('executable_path', 'extra_safe_path_dirs')
    def __init__(self, executable_path, extra_safe_path_dirs): self.executable_path, self.extra_safe_path_dirs = executable_path, extra_safe_path_dirs


def _repair(text):
    try: text.encode('utf-8'); return text
    except UnicodeEncodeError: return text.encode('utf-8', 'surrogateescape').decode('utf-8', 'replace')


def _once(key, fn):
    if (hit := _cache.get(key, _MISS)) is not _MISS: return hit
    with _cache_lock:
        if key not in _cache: _cache[key] = fn()
        return _cache[key]
def home_directory():
    def _get():
        try: return pwd.getpwuid(os.getuid()).pw_dir
        except KeyError: return '/'
    return _once('home', _get)
def temporary_directory():
    def _get():
        try: return os.confstr(65537) or '/tmp/'
        except (OSError, ValueError): return '/tmp/'
    return _once('temp', _get)
def trusted_tool_paths():
    h = home_directory()
    return ['/opt/homebrew/bin', '/usr/local/bin', h + '/.local/bin', h + '/.cargo/bin', h + '/.npm-global/bin', h + '/.volta/bin',
            h + '/.asdf/shims', h + '/.local/share/mise/shims', h + '/Library/pnpm', h + '/.bun/bin', '/Applications/Antigravity.app/Contents/Resources/app/bin']
def legacy_fallback_paths(): return [home_directory() + '/.claude/local']
def posix_env(key): return source_environment().get(key) or None
def resolve_symlinks(path): r = os.path.realpath(path); return r[8:] if r.startswith('/private/') and os.path.exists(r[8:]) else r
def _parent_dir(path): p = path.rstrip('/'); s = p.rfind('/'); return '/' if s <= 0 else p[:s]


def source_environment():
    def _get():
        env = {_repair(k): _repair(v) for k, v in os.environ.items()}
        if not env.get('LC_ALL') and env.get('LC_CTYPE') in _COERCED_LC_CTYPE:
            from .macos import exec_environment
            if (orig := exec_environment()) is not None:
                if 'LC_CTYPE' in orig: env['LC_CTYPE'] = _repair(orig['LC_CTYPE'])
                else: env.pop('LC_CTYPE', None)
        return env
    return _once('env', _get)


def is_inside_forbidden_temp(path):
    def _get():
        prefixes, tmp, segs = ['/tmp', '/private/tmp', '/var/tmp', '/private/var/tmp', '/var/folders', '/private/var/folders'], temporary_directory(), []
        for s in tmp[1:].split('/'):
            if s == '..':
                if segs: segs.pop()
            elif s != '.': segs.append(s)
        for raw in ('/' + '/'.join(segs), resolve_symlinks(tmp)):
            if (p := raw.lower().rstrip('/') or '/') != '/' and p not in prefixes: prefixes.append(p)
        return tuple(prefixes)
    low = path.lower()
    return any(low == p or low.startswith(p + '/') for p in _once('temp_pfx', _get))


def _is_safe_owner(info, uid, temp_root=False):
    return info.st_uid in (uid, 0) and (temp_root or (not info.st_mode & stat.S_IWOTH and (not info.st_mode & stat.S_IWGRP or info.st_gid in (0, 80))))


def _resolve_and_validate(raw, allow_file, allow_temp):
    if not raw.startswith('/') or '\0' in raw or '..' in (parts := [p for p in raw.split('/') if p]): return None
    uid = os.getuid()
    try: info = os.lstat('/')
    except OSError: return None
    if not stat.S_ISDIR(info.st_mode) or not _is_safe_owner(info, uid): return None
    resolved, queue, hops = [], parts[::-1], 0
    while queue:
        if (comp := queue.pop()) in ('', '.'): continue
        if comp == '..':
            if resolved: resolved.pop()
            continue
        cur = '/' + '/'.join(resolved + [comp])
        if not allow_temp and is_inside_forbidden_temp(cur): return None
        try: info = os.lstat(cur)
        except (OSError, ValueError): return None
        kind = stat.S_IFMT(info.st_mode)
        if kind == stat.S_IFLNK:
            if info.st_uid not in (uid, 0) or hops >= 40: return None
            hops += 1
            try: target = os.readlink(os.fsencode(cur))[:1023].decode('utf-8', 'replace')
            except (OSError, ValueError): return None
            if not target or '\0' in target: return None
            if target.startswith('/'): resolved = []
            queue.extend(p for p in reversed(target.split('/')) if p)
        elif kind == stat.S_IFDIR:
            if not _is_safe_owner(info, uid, allow_temp and cur.lower() in _TEMP_ROOTS): return None
            resolved.append(comp)
        elif not queue and allow_file and kind == stat.S_IFREG: return (cur, True) if _is_safe_owner(info, uid) else None
        else: return None
    final = '/' + '/'.join(resolved)
    return None if not allow_temp and is_inside_forbidden_temp(final) else (final, False)


def _natural_key(name):
    parts = _NAT_SPLIT.split(name.lower())
    for i in range(1, len(parts), 2): parts[i] = int(parts[i])
    return tuple(parts), len(name), name
def safe_canonical_directory(path, allow_temp=False): return None if (res := _resolve_and_validate(path, False, allow_temp)) is None or res[1] else res[0]
def _validate_exec(path, allow_temp): return (res[0], _parent_dir(res[0])) if (res := _resolve_and_validate(path, True, allow_temp)) and res[1] and os.access(res[0], os.X_OK) else None


def find_executable_resolved(name):
    probed = set()

    def probe(d):
        if not d.startswith('/') or d in probed: return None
        probed.add(d); cand = ('/' + name) if d == '/' else (d + '/' + name)
        try: os.lstat(cand)
        except (OSError, ValueError): return None
        if safe_canonical_directory(d) is None or (val := _validate_exec(cand, False)) is None: return None
        valid, parent = val; orig, extra = _parent_dir(cand), []
        if orig != parent and (co := safe_canonical_directory(orig)): extra.append(co)
        if parent not in extra: extra.append(parent)
        return ResolvedExecutable(valid, extra)

    for d in (*trusted_tool_paths(), *SYSTEM_SAFE_PATHS):
        if (found := probe(d)): return found
    h = home_directory()
    for root, bdir in ((h + '/.nvm/versions/node', 'bin'), (h + '/Library/Application Support/fnm/node-versions', 'installation/bin'), (h + '/.local/share/fnm/node-versions', 'installation/bin')):
        try: os.lstat(root)
        except (OSError, ValueError): continue
        if safe_canonical_directory(root) is None: continue
        try: names = [e.decode('utf-8', 'replace') for e in os.listdir(os.fsencode(root))]
        except (OSError, ValueError): continue
        for entry in sorted(names, key=_natural_key, reverse=True)[:64]:
            if (found := probe(f'{root}/{entry}/{bdir}')): return found
    for d in (*(posix_env('PATH') or '').split(':'), *legacy_fallback_paths()):
        if d and (found := probe(d)): return found
    return None


def resolve_provider_executable(name):
    if not FIXTURES: return find_executable_resolved(name)
    return None if (val := _validate_exec(_parent_dir(_repair(sys.argv[0])) + '/' + name, True)) is None else ResolvedExecutable(val[0], [val[1]])


def provider_environment(provider, extra_safe_path_dirs):
    env = {k: v for k in ALLOWED_ENVIRONMENT_KEYS if (v := posix_env(k)) is not None}
    if not any(k in env for k in PROXY_ENVIRONMENT_KEYS):
        now = time.monotonic()
        with _proxy_lock:
            if now - _proxy_cache[0] >= 1.0 or _proxy_cache[0] < 0:
                from .macos import system_proxy_settings
                _proxy_cache[1], _proxy_cache[0] = system_proxy_environment(system_proxy_settings()), now
            for k, v in _proxy_cache[1].items(): env.setdefault(k, v)
    env.setdefault('HOME', home_directory()); env.setdefault('LANG', 'en_US.UTF-8')
    now = time.monotonic()
    with _cache_lock:
        if _trusted_cache[0] < 0 or _trusted_cache[1] != FIXTURES or now - _trusted_cache[0] >= TRUSTED_CACHE_TTL:
            _trusted_cache[:] = [now, FIXTURES, tuple(d for p in trusted_tool_paths() if (d := safe_canonical_directory(p, FIXTURES)))]
        trusted = _trusted_cache[2]
    parts = list(SYSTEM_SAFE_PATHS)
    for d in extra_safe_path_dirs or ():
        if d not in parts and (c := safe_canonical_directory(d, FIXTURES)) and c not in parts: parts.append(c)
    env['PATH'] = ':'.join([*parts, *(d for d in trusted if d not in parts)])
    if (key := provider.config_variable) and (path := posix_env(key)) is not None:
        directory = safe_canonical_directory(path, FIXTURES) if path.startswith('/') and not any(ord(c) < 32 or c == '\x7f' for c in path) else None
        try: info = os.stat(directory) if directory is not None else None
        except (OSError, ValueError): info = None
        if info is None or info.st_uid != os.getuid() or info.st_mode & 0o022: raise ProviderError(INVALID_CONFIGURATION)
        env[key] = directory
    return env


def _host(raw):
    if not (sub := raw.strip(' \t')): return None
    if len(sub) <= 253 and _DNS_RE.fullmatch(sub) is not None: return sub
    if 2 <= len(sub) <= 45 and ':' in sub and '%' not in sub and not any(ord(c) < 32 or ord(c) == 127 for c in sub):
        import _socket
        try: _socket.inet_pton(_socket.AF_INET6, sub); return '[' + sub + ']'
        except (OSError, ValueError, UnicodeError): return None
    return None


def system_proxy_environment(settings):
    from .macos import Number
    env = {}
    for pfx in ('HTTPS', 'HTTP'):
        en, host, port = settings.get(pfx + 'Enable'), settings.get(pfx + 'Proxy'), settings.get(pfx + 'Port')
        if (isinstance(en, Number) and en.bool_value is True and isinstance(host, str) and isinstance(port, Number)
                and not port.is_bool and 1 <= port.int_value <= 65_535 and (clean := _host(host)) is not None):
            env[pfx + '_PROXY'] = env[pfx.lower() + '_proxy'] = f'http://{clean}:{port.int_value}'
    if not env: return {}
    no_proxy, exc = ['localhost', '127.0.0.1', '::1'], settings.get('ExceptionsList')
    if isinstance(exc, list) and all(isinstance(e, str) for e in exc):
        for raw in exc[:64]:
            sub = raw.strip(' \t'); sub = sub[1:] if sub.startswith('*.') else sub
            if _EX_RE.fullmatch(sub) is not None and sub not in no_proxy: no_proxy.append(sub)
    env['NO_PROXY'] = env['no_proxy'] = ','.join(no_proxy)
    return env
