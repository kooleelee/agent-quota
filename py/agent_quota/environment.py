"""Port of Sources/Core/CLIEnvironment.swift: safe CLI discovery and the child-process environment.

Paths are spelled the way Foundation spells them, because they reach the child (its PATH and the
executable path): see the URL helpers at the end and py/README.md, "Foundation behaviour".
"""
import os
import pwd
import re
import stat
import sys

from .models import INVALID_CONFIGURATION, ProviderError
from .text import WHITESPACES, trim

# Offline fixtures: CLIs are looked up next to the launcher and temporary folders are allowed.
# Only the test launcher turns this on (Tests/test_parity.py); no variable or argument can.
FIXTURES = False

SYSTEM_SAFE_PATHS = ('/usr/bin', '/bin', '/usr/sbin', '/sbin')
ALLOWED_ENVIRONMENT_KEYS = ('HOME', 'USER', 'LOGNAME', 'TMPDIR', 'LANG', 'LC_ALL', 'LC_CTYPE', 'XDG_CONFIG_HOME',
                            'XDG_DATA_HOME', 'XDG_CACHE_HOME', 'HTTP_PROXY', 'HTTPS_PROXY', 'NO_PROXY',
                            'http_proxy', 'https_proxy', 'no_proxy')
PROXY_ENVIRONMENT_KEYS = ('HTTP_PROXY', 'HTTPS_PROXY', 'http_proxy', 'https_proxy')
_SYSTEM_TEMP_ROOTS = ('/tmp', '/private/tmp', '/var/tmp', '/private/var/tmp')


class ResolvedExecutable:
    __slots__ = ('executable_path', 'extra_safe_path_dirs')

    def __init__(self, executable_path, extra_safe_path_dirs):
        self.executable_path = executable_path
        # Validated parent directories (both original symlink bin dir and resolved target dir).
        self.extra_safe_path_dirs = extra_safe_path_dirs


def home_directory():
    """NSHomeDirectory(): the account's home folder; $HOME is ignored."""
    try:
        return pwd.getpwuid(os.getuid()).pw_dir
    except KeyError:
        return '/'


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


_forbidden_prefixes = None


def _forbidden_temp_prefixes():
    global _forbidden_prefixes
    if _forbidden_prefixes is None:
        prefixes = ['/tmp', '/private/tmp', '/var/tmp', '/private/var/tmp', '/var/folders', '/private/var/folders']
        temporary = temporary_directory()
        for path in (url_standardized_path(temporary).lower(), resolve_symlinks(temporary).lower()):
            if path and path != '/':
                trimmed = path[:-1] if path.endswith('/') else path
                if trimmed not in prefixes:
                    prefixes.append(trimmed)
        _forbidden_prefixes = prefixes
    return _forbidden_prefixes


def is_inside_forbidden_temp(resolved_path):
    lower = resolved_path.lower()
    return any(lower == prefix or lower.startswith(prefix + '/') for prefix in _forbidden_temp_prefixes())


# Python's locale coercion (PEP 538): with LC_ALL unset or empty and the C locale (no LANG, LANG=C or an
# unknown locale), the interpreter sets LC_CTYPE to the first of these that works before any of our
# code runs. Swift never changes its environment, so the CLIs must not see that value either.
_COERCED_LC_CTYPE = ('C.UTF-8', 'C.utf8', 'UTF-8')
_source = None


def source_environment():
    """ProcessInfo.processInfo.environment: os.environ with LC_CTYPE as the process received it."""
    global _source
    if _source is None:
        env = dict(os.environ)
        if not env.get('LC_ALL') and env.get('LC_CTYPE') in _COERCED_LC_CTYPE:
            from .macos import exec_environment
            original = exec_environment()
            if original is not None:
                if 'LC_CTYPE' in original:
                    env['LC_CTYPE'] = original['LC_CTYPE']
                else:
                    del env['LC_CTYPE']
        _source = env
    return _source


def provider_environment(provider, extra_safe_path_dirs):
    """Fail closed rather than accidentally querying the default account. Never forward one
    provider's configuration override to another provider or to a client command."""
    source = source_environment()
    env = whitelisted_environment(source, extra_safe_path_dirs)
    key = provider.config_variable
    if key is None:
        return env
    path = source.get(key)
    if path:
        directory = None
        if path.startswith('/') and not _has_control_characters(path):
            directory = safe_canonical_directory(path, FIXTURES)
        try:
            info = os.stat(directory) if directory is not None else None
        except (OSError, ValueError):
            info = None
        if info is None or info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise ProviderError(INVALID_CONFIGURATION)
        env[key] = directory
    return env


def _has_control_characters(text):
    """CharacterSet.controlCharacters: General Category Cc and Cf."""
    import unicodedata
    return any(unicodedata.category(character) in ('Cc', 'Cf') for character in text)


def whitelisted_environment(source, extra_safe_path_dirs):
    env = {}
    for key in ALLOWED_ENVIRONMENT_KEYS:
        value = source.get(key)
        if value:
            env[key] = value
    # Hosts without a shell get no proxy variables, while the CLIs only read those variables and
    # ignore the macOS proxy settings. Explicit variables always win; otherwise mirror the system HTTP(S) proxy.
    if not any(key in env for key in PROXY_ENVIRONMENT_KEYS):
        from .macos import system_proxy_settings
        for key, value in system_proxy_environment(system_proxy_settings()).items():
            env.setdefault(key, value)
    env.setdefault('HOME', home_directory())
    env.setdefault('LANG', 'en_US.UTF-8')
    # System directories first, then canonical extra dirs (e.g. an nvm bin dir with the matching
    # `node`), then the trusted tool directories. Never put an unresolved symlink path into PATH.
    parts = list(SYSTEM_SAFE_PATHS)
    for directory in list(extra_safe_path_dirs) + trusted_tool_paths():
        canonical = safe_canonical_directory(directory, FIXTURES)
        if canonical is not None and canonical not in parts:
            parts.append(canonical)
    env['PATH'] = ':'.join(parts)
    return env


_HOST = re.compile('[A-Za-z0-9.\\-]{1,253}')
_IPV6 = re.compile('[0-9A-Fa-f:]{2,39}')
_EXCEPTION = re.compile('[A-Za-z0-9.\\-:/]{1,253}')


def system_proxy_environment(settings):
    """Proxy variables matching the enabled HTTP / HTTPS proxies in `settings` (macos.Number values
    for numbers). Hosts and ports are validated; credentials, SOCKS and PAC are not carried over."""
    from .macos import Number

    def proxy_url(prefix):
        enable, raw_host, port = (settings.get(prefix + name) for name in ('Enable', 'Proxy', 'Port'))
        if not isinstance(enable, Number) or not enable.bool_value or not isinstance(raw_host, str):
            return None
        if not isinstance(port, Number) or not 1 <= port.int_value <= 65_535:
            return None
        host = trim(raw_host, WHITESPACES)
        if _HOST.fullmatch(host):
            pass
        elif _IPV6.fullmatch(host):
            host = '[' + host + ']'
        else:
            return None
        return f'http://{host}:{port.int_value}'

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
        entry = trim(raw, WHITESPACES)
        if entry.startswith('*.'):
            entry = entry[1:]
        if _EXCEPTION.fullmatch(entry) and entry not in no_proxy:
            no_proxy.append(entry)
    env['NO_PROXY'] = env['no_proxy'] = ','.join(no_proxy)
    return env


def legacy_fallback_paths():
    """Searched last: Claude Code's older per-user install (~/.claude/local/claude)."""
    return [home_directory() + '/.claude/local']


def find_executable_resolved(name):
    """Keep both the original bin directory and the resolved parent for Node shims."""
    probed = set()

    def probe(directory):
        if not directory.startswith('/') or directory in probed:
            return None
        probed.add(directory)
        candidate = ns_appending_path_component(directory, name)
        # lstat never follows symlinks: skip directories without the CLI before checking ancestors.
        try:
            os.lstat(candidate)
        except (OSError, ValueError):
            return None
        if safe_canonical_directory(directory) is None:
            return None
        return resolve_with_safe_dirs(candidate)

    for stage in (trusted_tool_paths, lambda: SYSTEM_SAFE_PATHS, dynamic_version_manager_paths):
        for directory in stage():
            resolved = probe(directory)
            if resolved:
                return resolved
    inherited = source_environment().get('PATH')
    if inherited is not None:
        for directory in inherited.split(':'):
            resolved = probe(directory) if directory else None
            if resolved:
                return resolved
    for directory in legacy_fallback_paths():
        resolved = probe(directory)
        if resolved:
            return resolved
    return None


def resolve_provider_executable(name):
    if FIXTURES:
        # Never fall back to host tools when a fixture is missing or invalid.
        path = url_deleting_last_component(os.path.abspath(sys.argv[0])) + '/' + name
        validated = validate_executable_with_parent(path, True)
        return None if validated is None else ResolvedExecutable(validated[0], [validated[1]])
    return find_executable_resolved(name)


def resolve_with_safe_dirs(candidate):
    validated = validate_executable_with_parent(candidate, False)
    if validated is None:
        return None
    valid_path, canonical_resolved_parent = validated
    original_parent = url_deleting_last_component(candidate)
    extra = []
    # Always emit canonical paths so a symlink swap cannot enter PATH, while keeping the original
    # parent so nvm/npm-global shims still find a sibling `bin/node`.
    if original_parent == canonical_resolved_parent:
        extra.append(canonical_resolved_parent)
    else:
        canonical_original_parent = safe_canonical_directory(original_parent)
        if canonical_original_parent is not None:
            extra.append(canonical_original_parent)
        if canonical_resolved_parent not in extra:
            extra.append(canonical_resolved_parent)
    return ResolvedExecutable(valid_path, extra)


def _natural_key(name):
    """An approximation of localizedStandardCompare: case-insensitive, numbers by value."""
    return [(0, int(part), '') if part.isdigit() else (1, 0, part.lower())
            for part in re.split('([0-9]+)', name) if part]


def dynamic_version_manager_paths(max_entries=64):
    """Bounded discovery of nvm and fnm Node bin directories, newest version first."""
    home = home_directory()
    roots = [(home + '/.nvm/versions/node', 'bin'),
             (home + '/Library/Application Support/fnm/node-versions', 'installation/bin'),
             (home + '/.local/share/fnm/node-versions', 'installation/bin')]
    results = []
    for root, bin_dir in roots:
        if safe_canonical_directory(root) is None:
            continue
        try:
            entries = os.listdir(root)
        except OSError:
            continue
        entries.sort(key=_natural_key, reverse=True)
        results += [f'{root}/{entry}/{bin_dir}' for entry in entries[:max_entries]]
    return results


def _is_safe_owner_and_mode(info, uid, allow_system_temp_root=False):
    """Owned by the current user or root; not world-writable; group-writable only for wheel (0) or
    admin (80, Homebrew `/opt/homebrew/bin` compatibility)."""
    if info.st_uid != uid and info.st_uid != 0:
        return False
    if not allow_system_temp_root:
        if info.st_mode & stat.S_IWOTH:
            return False
        if info.st_mode & stat.S_IWGRP and info.st_gid not in (0, 80):
            return False
    return True


def _validate_lexical_prefix_chain(raw_path, allow_leaf_regular_file, allow_temp):
    """Check every lexical prefix with lstat before resolving symlinks, so a symlink inside an
    untrusted or temporary folder cannot bypass the temp and ancestor checks."""
    if not raw_path.startswith('/'):
        return False
    if '..' in raw_path.split('/'):
        return False
    standardized = url_standardized_path(raw_path)
    if not allow_temp and is_inside_forbidden_temp(standardized):
        return False
    uid = os.getuid()
    current = standardized
    is_leaf = True
    while True:
        try:
            info = os.lstat(current)
        except (OSError, ValueError):
            return False
        kind = stat.S_IFMT(info.st_mode)
        if kind == stat.S_IFLNK:
            if info.st_uid != uid and info.st_uid != 0:
                return False
        elif kind == stat.S_IFDIR:
            if not _is_safe_owner_and_mode(info, uid, allow_temp and current in _SYSTEM_TEMP_ROOTS):
                return False
        elif is_leaf and allow_leaf_regular_file and kind == stat.S_IFREG:
            if not _is_safe_owner_and_mode(info, uid):
                return False
        else:
            return False
        is_leaf = False
        if current == '/':
            break
        parent = url_deleting_last_component(current)
        if parent == current:
            break
        current = parent
    return True


def safe_canonical_directory(path, allow_temp=False):
    """Check the lexical and resolved ancestor chains. Return the checked path without resolving it again."""
    if not _validate_lexical_prefix_chain(path, False, allow_temp):
        return None
    resolved = resolve_symlinks(path)
    if not allow_temp and is_inside_forbidden_temp(resolved):
        return None
    uid = os.getuid()
    current = resolved
    while True:
        try:
            info = os.stat(current)
        except (OSError, ValueError):
            return None
        if not stat.S_ISDIR(info.st_mode) or not _is_safe_owner_and_mode(
                info, uid, allow_temp and current in _SYSTEM_TEMP_ROOTS):
            return None
        if current == '/':
            break
        parent = url_deleting_last_component(current)
        if parent == current:
            break
        current = parent
    return resolved


def validate_executable_with_parent(path, allow_temp):
    if not _validate_lexical_prefix_chain(path, True, allow_temp):
        return None
    resolved = resolve_symlinks(path)
    canonical_parent = safe_canonical_directory(url_deleting_last_component(resolved), allow_temp)
    if canonical_parent is None:
        return None
    try:
        info = os.stat(resolved)
    except (OSError, ValueError):
        return None
    if (not stat.S_ISREG(info.st_mode) or not _is_safe_owner_and_mode(info, os.getuid())
            or not os.access(resolved, os.X_OK)):
        return None
    return resolved, canonical_parent


# Foundation path spellings (probed; py/README.md, "Foundation behaviour").

def url_standardized_path(path):
    """URL(fileURLWithPath:).standardized.path: drops "." segments and the trailing slash and
    resolves ".." lexically, but keeps empty segments ("/usr//bin" stays as is)."""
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


def url_deleting_last_component(path):
    """URL(fileURLWithPath:).deletingLastPathComponent().path for paths without "..":
    "/usr//bin" → "/usr", "/tmp" → "/"."""
    if path == '/':
        return '/'
    parent = path.rstrip('/')
    parent = parent[:parent.rfind('/')].rstrip('/')
    return parent or '/'


def resolve_symlinks(path):
    """URL.resolvingSymlinksInPath().path: resolves symlinks, ".", ".." and "//", and strips a
    leading /private when the path without it exists (/private/var/folders → /var/folders)."""
    resolved = os.path.realpath(path)
    if resolved.startswith('/private/') and os.path.exists(resolved[8:]):
        return resolved[8:]
    return resolved


def ns_appending_path_component(directory, name):
    """NSString.appendingPathComponent: collapses repeated slashes and drops a trailing one."""
    base = re.sub('/+', '/', directory)
    if len(base) > 1 and base.endswith('/'):
        base = base[:-1]
    return (base if base.endswith('/') else base + '/') + name
