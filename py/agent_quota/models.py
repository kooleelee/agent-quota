"""Port of Sources/Core/Models.swift: provider identity, quota values, errors and countdowns."""
import math
import re
import time

from .text import sanitize_text


class Provider:
    __slots__ = ('id', 'display_name', 'cli_name', 'login_hint', 'config_variable')

    def __init__(self, id, display_name, cli_name, login_hint, config_variable):
        self.id = id
        self.display_name = display_name
        self.cli_name = cli_name
        self.login_hint = login_hint
        # The variable that points this provider's CLI at another configuration directory.
        self.config_variable = config_variable


CODEX = Provider('codex', 'Codex', 'codex', 'codex login', 'CODEX_HOME')
CLAUDE_CODE = Provider('claudeCode', 'Claude Code', 'claude', 'claude auth login', 'CLAUDE_CONFIG_DIR')
ANTIGRAVITY = Provider('antigravity', 'Antigravity (Gemini)', 'agy', 'agy login', None)
PROVIDERS = (CODEX, CLAUDE_CODE, ANTIGRAVITY)

# Periods are ('minutes'|'hours'|'days', n) or UNKNOWN_PERIOD.
UNKNOWN_PERIOD = ('unknown', 0)


class Scheduled:
    __slots__ = ('epoch',)

    def __init__(self, epoch):
        self.epoch = epoch


UNTOUCHED = 'untouched'
UNKNOWN = 'unknown'

MAX_GROUPS_PER_PROVIDER = 16
MAX_WINDOWS_PER_GROUP = 8
# Reasonable Unix timestamp bounds: 1970-01-02 .. 2100-01-01
MIN_VALID_EPOCH = 86_400.0
MAX_VALID_EPOCH = 4_102_444_800.0
FULL_QUOTA_THRESHOLD = 0.999
TITLE_LIMIT = 24


def is_valid_epoch(seconds):
    return math.isfinite(seconds) and MIN_VALID_EPOCH < seconds < MAX_VALID_EPOCH


def reset_state(epoch, remaining_fraction):
    """No reset time, or the 1970 placeholder, means untouched only when the window is actually
    full; a plausible date is scheduled; anything else is unknown."""
    if epoch is None or not math.isfinite(epoch) or not epoch > MIN_VALID_EPOCH:
        return UNTOUCHED if remaining_fraction >= FULL_QUOTA_THRESHOLD else UNKNOWN
    return Scheduled(epoch) if is_valid_epoch(epoch) else UNKNOWN


def clamp_fraction(raw):
    if not math.isfinite(raw):
        return 0.0
    return min(max(raw, 0.0), 1.0)


def rounded(value):
    """Swift `Double.rounded()`: to nearest, ties away from zero (Python's round() ties to even)."""
    magnitude = abs(value)
    whole = math.floor(magnitude)
    result = int(whole) + (1 if magnitude - whole >= 0.5 else 0)
    return -result if value < 0 else result


class QuotaWindow:
    __slots__ = ('period', 'caption', 'remaining_fraction', 'reset_state')

    def __init__(self, period, remaining_fraction, reset_state, caption=''):
        self.period = period
        self.caption = sanitize_text(caption, 16)
        self.remaining_fraction = clamp_fraction(remaining_fraction)
        self.reset_state = reset_state

    @property
    def remaining_percent(self):
        return rounded(self.remaining_fraction * 100.0)


class QuotaGroup:
    __slots__ = ('short_title', 'windows')

    def __init__(self, short_title, windows):
        self.short_title = sanitize_text(short_title, TITLE_LIMIT)
        self.windows = list(windows)[:MAX_WINDOWS_PER_GROUP]


class ProviderSnapshot:
    __slots__ = ('groups', 'using_overage')

    def __init__(self, groups, using_overage=False):
        self.groups = list(groups)[:MAX_GROUPS_PER_PROVIDER]
        self.using_overage = using_overage


# Error kinds (ProviderErrorKind). NOT_PORTED exists only in this port, for unported providers.
CLI_NOT_FOUND = 'cliNotFound'
INVALID_CONFIGURATION = 'invalidConfiguration'
AUTH_REQUIRED = 'authRequired'
NETWORK_FAILURE = 'networkFailure'
TIMEOUT = 'timeout'
OUTPUT_LIMIT_EXCEEDED = 'outputLimitExceeded'
INVALID_RESPONSE = 'invalidResponse'
PROCESS_FAILED = 'processFailed'
CANCELLED = 'cancelled'
PAUSED = 'paused'
NOT_PORTED = 'notPorted'


class ProviderError(Exception):
    """Errors may cross a thread boundary; never keep provider output in them."""

    def __init__(self, kind):
        super().__init__(kind)
        self.kind = kind


# Whole words only: "tls" and "dns" also occur inside unrelated words.
_TLS_OR_DNS = re.compile(r'(?i)\b(tls|dns)\b')
_HTTP_401 = re.compile(r'(?i)(\bhttp[^\s]{0,12}\s+401\b|\bstatus(?:\s*code)?\s*[:=]?\s*401\b|\b401\s+unauthorized\b)')

_AUTH = ('unauthenticated', 'not authenticated', 'unauthorized', 'not logged in', 'login required',
         'invalid_grant')
_AUTH_LATE = ('sign in',)
_AUTH_TAIL = ('run /login', 'token revoked', 'reached its time limit',
              # Codex `account/rateLimits/read` when logged out / signed in with an API key only. Kept
              # exact: a bare "authentication required" also appears in `proxy authentication required`.
              'account authentication required', 'chatgpt authentication required')
_TIMEOUT = ('timed out', 'i/o timeout', 'context deadline exceeded', 'deadline exceeded', 'request timeout')
_NETWORK = ('could not resolve host', 'no such host', 'failed to lookup address', 'network is unreachable',
            'no route to host', 'connection refused', 'connection reset', 'connection closed',
            'error sending request for url', 'proxyconnect', 'dial tcp', 'unexpected eof')
_NETWORK_TAIL = ('offline', 'status = unavailable', '502 bad gateway', '503 service unavailable',
                 '504 gateway timeout')


def classify_failure(raw_detail):
    lower = raw_detail.lower()
    if (any(word in lower for word in _AUTH) or _HTTP_401.search(raw_detail)
            or any(word in lower for word in _AUTH_LATE)
            or ('auth' in lower and 'expired' in lower) or ('login' in lower and 'expired' in lower)
            or any(word in lower for word in _AUTH_TAIL)):
        return ProviderError(AUTH_REQUIRED)
    if any(word in lower for word in _TIMEOUT):
        return ProviderError(TIMEOUT)
    if (any(word in lower for word in _NETWORK) or _TLS_OR_DNS.search(raw_detail)
            or any(word in lower for word in _NETWORK_TAIL)):
        return ProviderError(NETWORK_FAILURE)
    return ProviderError(PROCESS_FAILED)


_MAX_SAFE_INTERVAL = 365.0 * 100.0 * 86_400.0


def format_short_countdown(state, now=None):
    """QuotaFormatter.formatShortCountdown: Full, --, Now, or "Nd Mh" / "Nh Mm" / "Nm"."""
    if state is UNTOUCHED:
        return 'Full'
    if state is UNKNOWN:
        return '--'
    now = time.time() if now is None else now
    raw_delta = state.epoch - now
    if not is_valid_epoch(state.epoch) or not math.isfinite(raw_delta):
        return '--'
    delta = int(min(max(raw_delta, -_MAX_SAFE_INTERVAL), _MAX_SAFE_INTERVAL))  # toward zero
    if raw_delta <= 0:
        return 'Now'
    days = delta // 86_400
    hours = (delta % 86_400) // 3_600
    minutes = (delta % 3_600) // 60
    if days > 0:
        return f'{days}d {hours}h' if hours > 0 else f'{days}d'
    if hours > 0:
        return f'{hours}h {minutes}m' if minutes > 0 else f'{hours}h'
    return f'{max(minutes, 1)}m'
