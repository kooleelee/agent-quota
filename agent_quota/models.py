"""Port of the 2.x Swift Tests/reference/Core/Models.swift: provider identity, quota values, ASCII helpers, dates, errors
and countdowns. JSON lives in jsonvalue.py, the text sanitizer in text.py."""
import math
import re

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

SLUG = 'agent-quota'
CLAUDE_DIRECTORY = 'com.koolee.agent-quota.claude-cli'

# ASCII helpers on bytes (Models.swift). Indexing bytes gives ints.


def is_alpha(c):
    return 97 <= (c | 32) <= 122


def is_digit(c):
    return 48 <= c <= 57


def is_word(c):
    return 97 <= (c | 32) <= 122 or 48 <= c <= 57 or c == 95


def is_space(c):
    return c == 32 or 9 <= c <= 13


def find_ci(hay, needle, start=0):
    """asciiFindCI: `needle` is lowercase ASCII bytes; -1 when absent."""
    return hay.lower().find(needle, start) if needle else -1


def has_prefix_ci(hay, at, literal):
    return at + len(literal) <= len(hay) and hay[at:at + len(literal)].lower() == literal


def trim_range(b, spaces_only=False):
    """asciiTrim: bytes <= 32 (or only spaces and tabs) off both ends; returns (start, end)."""
    s, e = 0, len(b)
    if spaces_only:
        while s < e and b[s] in (32, 9):
            s += 1
        while e > s and b[e - 1] in (32, 9):
            e -= 1
    else:
        while s < e and b[s] <= 32:
            s += 1
        while e > s and b[e - 1] <= 32:
            e -= 1
    return s, e


_INT_LIMIT = 2 ** 63


def parse_uint(b, s, e):
    """asciiUInt: ASCII digits only; None when empty or past Int.max."""
    if s >= e:
        return None
    part = b[s:e]
    if not part.isdigit():
        return None
    value = int(part)
    return value if value < _INT_LIMIT else None


def civil_to_epoch(year, month, day, hour, minute, second=0):
    if not (1 <= year <= 9999 and 1 <= month <= 12 and 0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59):
        return None
    leap = (year % 4 == 0 and year % 100 != 0) or year % 400 == 0
    last = (29 if leap else 28) if month == 2 else (30 if month in (4, 6, 9, 11) else 31)
    if not 1 <= day <= last:
        return None
    y = year - 1 if month <= 2 else year
    era = y // 400
    yoe = y - era * 400
    doy = (153 * (month + (-3 if month > 2 else 9)) + 2) // 5 + day - 1
    return ((era * 146_097 + yoe * 365 + yoe // 4 - yoe // 100 + doy - 719_468) * 86_400
            + hour * 3600 + minute * 60 + second)


def civil_from_epoch(epoch):
    z = epoch // 86_400 + 719_468
    era = z // 146_097
    doe = z - era * 146_097
    yoe = (doe - doe // 1460 + doe // 36524 - doe // 146096) // 365
    doy = doe - (365 * yoe + yoe // 4 - yoe // 100)
    mp = (5 * doy + 2) // 153
    m = mp + (3 if mp < 10 else -9)
    return yoe + era * 400 + (1 if m <= 2 else 0), m, doy - (153 * mp + 2) // 5 + 1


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
MIN_VALID_EPOCH = 86_400.0
MAX_VALID_EPOCH = 4_102_444_800.0
FULL_QUOTA_THRESHOLD = 0.999
TITLE_LIMIT = 24


REFERENCE_DATE = 978_307_200.0  # 2001-01-01, where Foundation's Date keeps its value


def swift_date(seconds):
    """Date(timeIntervalSince1970:).timeIntervalSince1970: Date stores seconds since 2001, so a
    fraction can lose its last bits on the way there and back."""
    return (seconds - REFERENCE_DATE) + REFERENCE_DATE


def is_valid_epoch(seconds):
    return math.isfinite(seconds) and MIN_VALID_EPOCH < seconds < MAX_VALID_EPOCH


def reset_state(epoch, remaining_fraction):
    if epoch is None or not math.isfinite(epoch) or not epoch > MIN_VALID_EPOCH:
        return UNTOUCHED if remaining_fraction >= FULL_QUOTA_THRESHOLD else UNKNOWN
    return Scheduled(swift_date(epoch)) if is_valid_epoch(epoch) else UNKNOWN


def clamp_fraction(raw):
    return min(max(raw, 0.0), 1.0) if math.isfinite(raw) else 0.0


def rounded(value):
    """Swift `Double.rounded()`: to nearest, ties away from zero (Python's round() ties to even)."""
    magnitude = abs(value)
    whole = math.floor(magnitude)
    result = int(whole) + (1 if magnitude - whole >= 0.5 else 0)
    return -result if value < 0 else result


def parse_iso8601(raw):
    """QuotaWindow.parseISO8601: seconds since 1970 or None. `raw` is str or bytes."""
    b = raw.encode('utf-8', 'replace') if isinstance(raw, str) else raw
    s, e = trim_range(b)
    if e - s < 20:
        return None
    y, mo, d = parse_uint(b, s, s + 4), parse_uint(b, s + 5, s + 7), parse_uint(b, s + 8, s + 10)
    h, mi, sec = parse_uint(b, s + 11, s + 13), parse_uint(b, s + 14, s + 16), parse_uint(b, s + 17, s + 19)
    if (y is None or b[s + 4] != 45 or mo is None or b[s + 7] != 45 or d is None or b[s + 10] not in (84, 116, 32)
            or h is None or b[s + 13] != 58 or mi is None or b[s + 16] != 58 or sec is None):
        return None
    base = civil_to_epoch(y, mo, d, h, mi, sec)
    if base is None:
        return None
    p, frac = s + 19, 0.0
    if p < e and b[p] == 46:
        p += 1
        scale, saw = 0.1, False
        while p < e and is_digit(b[p]):
            frac += (b[p] - 48) * scale
            scale *= 0.1
            p += 1
            saw = True
        if not saw:
            return None
    if p >= e:
        return None
    if b[p] in (90, 122) and p + 1 == e:
        return swift_date(float(base) + frac)
    if b[p] not in (43, 45):
        return None
    sign = 1 if b[p] == 43 else -1
    p += 1
    oh = parse_uint(b, p, p + 2) if p + 2 <= e else None
    if oh is None or oh > 23:
        return None
    p += 2
    if p < e and b[p] == 58:
        p += 1
    om = parse_uint(b, p, p + 2) if p + 2 == e else None
    if om is None or om > 59:
        return None
    return swift_date(float(base - sign * (oh * 3600 + om * 60)) + frac)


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


class ProviderError(Exception):
    """Errors may cross a thread boundary; never keep provider output in them."""

    def __init__(self, kind):
        super().__init__(kind)
        self.kind = kind


def classify_failure(raw_detail):
    return ProviderError(classify_bytes(raw_detail.encode('utf-8', 'replace')))


_PAIRS = re.compile(rb'(?=(ac|au|ch|co|de|i/|ti|di|er|fa|ne|of|st|50|dn|tl|ex|in|ru|to|lo|no|pr|re|si|un|40))')
_NETWORK_WORDS = (b'dial tcp', b'error sending request for url', b'failed to lookup address',
                  b'network is unreachable', b'offline', b'status = unavailable', b'502 bad gateway',
                  b'503 service unavailable', b'504 gateway timeout')


def classify_bytes(b):
    """ProviderError.classifyBytes: one pass, keyed on the first two bytes of each phrase."""
    n = len(b)
    if n < 3:
        return PROCESS_FAILED
    lo = b.lower()

    def at(i, lit):
        return lo.startswith(lit, i)

    def http401(i):
        if not ((i == 0 or not is_word(b[i - 1])) and (i + 3 == n or not is_word(b[i + 3]))):
            return False
        j = i
        while j > 0 and is_space(b[j - 1]):
            j -= 1
        if j < i:
            k = j
            while k > 0 and not is_space(b[k - 1]):
                k -= 1
            if 4 <= j - k <= 16 and at(k, b'http'):
                return True
        p = j
        if p > 0 and b[p - 1] in (58, 61):
            p -= 1
            while p > 0 and is_space(b[p - 1]):
                p -= 1
        if p >= 4 and at(p - 4, b'code') and (p == 4 or not is_word(b[p - 5])):
            p -= 4
            while p > 0 and is_space(b[p - 1]):
                p -= 1
        return p >= 6 and at(p - 6, b'status') and (p == 6 or not is_word(b[p - 7]))

    f = 0  # 1:timeout 2:network 4:unauthorized 8:407 16:proxy 32:expired 64:auth 128:authority 256:login
    for match in _PAIRS.finditer(lo, 0, n - 1):
        i = match.start()
        p = match.group(1)
        if p == b'ac':
            if at(i, b'account authentication required'):
                return AUTH_REQUIRED
        elif p == b'au':
            f |= 128 if at(i, b'authority') else (64 if at(i, b'auth') else 0)
        elif p == b'ch':
            if at(i, b'chatgpt authentication required'):
                return AUTH_REQUIRED
        elif p == b'co':
            if at(i, b'context deadline exceeded'):
                f |= 1
            elif (at(i, b'connection refused') or at(i, b'connection reset') or at(i, b'connection closed')
                  or at(i, b'could not resolve host')):
                f |= 2
        elif p in (b'de', b'i/', b'ti'):
            if at(i, b'deadline exceeded') or at(i, b'i/o timeout') or at(i, b'timed out'):
                f |= 1
        elif p in (b'di', b'er', b'fa', b'ne', b'of', b'st', b'50'):
            if any(at(i, word) for word in _NETWORK_WORDS):
                f |= 2
        elif p in (b'dn', b'tl'):
            if lo[i + 2] == 115 and (i == 0 or not is_alpha(b[i - 1])) and (i + 3 == n or not is_alpha(b[i + 3])):
                f |= 2
        elif p == b'ex':
            if at(i, b'expired'):
                f |= 32
        elif p in (b'in', b'ru', b'to'):
            if at(i, b'invalid_grant') or at(i, b'run /login') or at(i, b'token revoked'):
                return AUTH_REQUIRED
        elif p == b'lo':
            if at(i, b'login required'):
                return AUTH_REQUIRED
            if at(i, b'login'):
                f |= 256
        elif p == b'no':
            if at(i, b'not authenticated') or at(i, b'not logged in'):
                return AUTH_REQUIRED
            if at(i, b'no such host') or at(i, b'no route to host'):
                f |= 2
        elif p == b'pr':
            f |= (2 if at(i, b'proxyconnect') else 0) | (16 if at(i, b'proxy') else 0)
        elif p == b're':
            if at(i, b'reached its time limit'):
                return AUTH_REQUIRED
            if at(i, b'request timeout'):
                f |= 1
        elif p == b'si':
            if at(i, b'sign in') and (i == 0 or not is_alpha(b[i - 1])):
                return AUTH_REQUIRED
        elif p == b'un':
            if at(i, b'unauthenticated'):
                return AUTH_REQUIRED
            f |= 4 if at(i, b'unauthorized') else (2 if at(i, b'unexpected eof') else 0)
        elif p == b'40':
            if b[i + 2] == 49 and http401(i):
                return AUTH_REQUIRED
            if b[i + 2] == 55:
                f |= 8
    if (f & 4 and (f & 24) != 24) or (f & 32 and (f & 256 or (f & 64 and not f & 128))):
        return AUTH_REQUIRED
    return TIMEOUT if f & 1 else (NETWORK_FAILURE if f & 2 else PROCESS_FAILED)


_MAX_SAFE = 365.0 * 100.0 * 86_400.0


def countdown_parts(state, now):
    """QuotaFormatter.countdownParts: (kind, major, minor); kinds 0 full, 1 unknown, 2 now, 3 days, 4 hours."""
    if state is UNTOUCHED:
        return 0, 0, 0
    if state is UNKNOWN:
        return 1, 0, 0
    raw = (state.epoch - REFERENCE_DATE) - (now - REFERENCE_DATE)  # Date.timeIntervalSince(_:)
    if not is_valid_epoch(state.epoch) or not math.isfinite(raw):
        return 1, 0, 0
    if raw <= 0:
        return 2, 0, 0
    d = int(min(max(raw, -_MAX_SAFE), _MAX_SAFE))
    day, hrs, mins = d // 86_400, (d % 86_400) // 3_600, (d % 3_600) // 60
    return (3, day, hrs) if day > 0 else (4, hrs, mins if hrs > 0 else max(mins, 1))
