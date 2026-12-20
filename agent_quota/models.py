"""Provider identity, quota values, dates, errors, fast failure classifier and countdowns."""
import math, re
from .text import sanitize_text


class Provider:
    __slots__ = ('id', 'display_name', 'cli_name', 'login_hint', 'config_variable')
    def __init__(self, id, display_name, cli_name, login_hint, config_variable):
        self.id, self.display_name, self.cli_name, self.login_hint, self.config_variable = id, display_name, cli_name, login_hint, config_variable


CODEX = Provider('codex', 'Codex', 'codex', 'codex login', 'CODEX_HOME')
CLAUDE_CODE = Provider('claudeCode', 'Claude Code', 'claude', 'claude auth login', 'CLAUDE_CONFIG_DIR')
ANTIGRAVITY = Provider('antigravity', 'Antigravity (Gemini)', 'agy', 'agy login', None)
PROVIDERS = (CODEX, CLAUDE_CODE, ANTIGRAVITY)

SLUG, CLAUDE_DIRECTORY = 'agent-quota', 'com.koolee.agent-quota.claude-cli'
UNKNOWN_PERIOD, UNTOUCHED, UNKNOWN = ('unknown', 0), 'untouched', 'unknown'
MAX_GROUPS_PER_PROVIDER, MAX_WINDOWS_PER_GROUP, TITLE_LIMIT = 16, 8, 24
MIN_VALID_EPOCH, MAX_VALID_EPOCH, FULL_QUOTA_THRESHOLD = 86_400.0, 4_102_444_800.0, 0.999
REFERENCE_DATE, _MAX_SAFE = 978_307_200.0, 365.0 * 100.0 * 86_400.0
CLI_NOT_FOUND, INVALID_CONFIGURATION, AUTH_REQUIRED = 'cliNotFound', 'invalidConfiguration', 'authRequired'
NETWORK_FAILURE, TIMEOUT, OUTPUT_LIMIT_EXCEEDED = 'networkFailure', 'timeout', 'outputLimitExceeded'
INVALID_RESPONSE, PROCESS_FAILED, CANCELLED, PAUSED = 'invalidResponse', 'processFailed', 'cancelled', 'paused'


class Scheduled:
    __slots__ = ('epoch',)
    def __init__(self, epoch): self.epoch = epoch
class QuotaWindow:
    __slots__ = ('period', 'caption', 'remaining_fraction', 'remaining_percent', 'reset_state')
    def __init__(self, period, remaining_fraction, reset_state, caption=''):
        rem = clamp_fraction(remaining_fraction)
        self.period, self.caption, self.remaining_fraction, self.remaining_percent, self.reset_state = (
            period, sanitize_text(caption, 16) if caption else '', rem, rounded(rem * 100.0), reset_state)
class QuotaGroup:
    __slots__ = ('short_title', 'windows')
    def __init__(self, short_title, windows):
        self.short_title, self.windows = sanitize_text(short_title, TITLE_LIMIT), list(windows)[:MAX_WINDOWS_PER_GROUP]
class ProviderSnapshot:
    __slots__ = ('groups', 'using_overage')
    def __init__(self, groups, using_overage=False):
        self.groups, self.using_overage = list(groups)[:MAX_GROUPS_PER_PROVIDER], using_overage
class ProviderError(Exception):
    def __init__(self, kind): super().__init__(kind); self.kind = kind


def swift_date(seconds): return (seconds - REFERENCE_DATE) + REFERENCE_DATE
def is_valid_epoch(seconds): return math.isfinite(seconds) and MIN_VALID_EPOCH < seconds < MAX_VALID_EPOCH
def clamp_fraction(raw): return min(max(raw, 0.0), 1.0) if math.isfinite(raw) else 0.0


def reset_state(epoch, remaining_fraction):
    if epoch is None or not math.isfinite(epoch) or not epoch > MIN_VALID_EPOCH:
        return UNTOUCHED if remaining_fraction >= FULL_QUOTA_THRESHOLD else UNKNOWN
    return Scheduled(swift_date(epoch)) if is_valid_epoch(epoch) else UNKNOWN


def rounded(value):
    mag = abs(value); whole = math.floor(mag)
    res = int(whole) + (1 if mag - whole >= 0.5 else 0)
    return -res if value < 0 else res
def civil_to_epoch(year, month, day, hour, minute, second=0):
    if not (1 <= year <= 9999 and 1 <= month <= 12 and 0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59): return None
    leap = (year % 4 == 0 and year % 100 != 0) or year % 400 == 0
    if not 1 <= day <= ((29 if leap else 28) if month == 2 else (30 if month in (4, 6, 9, 11) else 31)): return None
    y = year - 1 if month <= 2 else year; era = y // 400; yoe = y - era * 400
    doy = (153 * (month + (-3 if month > 2 else 9)) + 2) // 5 + day - 1
    return (era * 146_097 + yoe * 365 + yoe // 4 - yoe // 100 + doy - 719_468) * 86_400 + hour * 3600 + minute * 60 + second


def civil_from_epoch(epoch):
    z = epoch // 86_400 + 719_468; era = z // 146_097; doe = z - era * 146_097
    yoe = (doe - doe // 1460 + doe // 36524 - doe // 146096) // 365
    doy = doe - (365 * yoe + yoe // 4 - yoe // 100); mp = (5 * doy + 2) // 153; m = mp + (3 if mp < 10 else -9)
    return yoe + era * 400 + (1 if m <= 2 else 0), m, doy - (153 * mp + 2) // 5 + 1


_ISO_RE = re.compile(rb'[\x00-\x20]*([0-9]{4})-([0-9]{2})-([0-9]{2})[Tt ]([0-9]{2}):([0-9]{2}):([0-9]{2})(?:\.([0-9]+))?(?:([Zz])|([+-])([0-9]{2}):?([0-9]{2}))[\x00-\x20]*')
_HTTP401_RE = re.compile(rb'(?:(?<![^\x20\x09-\x0d])http[^\x20\x09-\x0d]{0,12}[\x20\x09-\x0d]+|(?<![a-z0-9_])status(?:[\x20\x09-\x0d]+code)?(?:[\x20\x09-\x0d]*[:=])?[\x20\x09-\x0d]*)(?<![a-z0-9_])401(?![a-z0-9_])')
_SIGNIN_RE, _DNSTLS_RE = re.compile(rb'(?<![a-z])sign in'), re.compile(rb'(?<![a-z])(?:dns|tls)(?![a-z])')


def parse_iso8601(raw):
    m = _ISO_RE.fullmatch(raw.encode('utf-8', 'replace') if isinstance(raw, str) else raw)
    if m is None or (base := civil_to_epoch(*(int(m.group(i)) for i in range(1, 7)))) is None: return None
    frac, scale = 0.0, 0.1
    for d in (m.group(7) or b''): frac += (d - 48) * scale; scale *= 0.1
    if m.group(8) is not None: return swift_date(float(base) + frac)
    oh, om = int(m.group(10)), int(m.group(11))
    return None if oh > 23 or om > 59 else swift_date(float(base - (1 if m.group(9) == b'+' else -1) * (oh * 3600 + om * 60)) + frac)


def classify_failure(raw_detail): return ProviderError(classify_bytes(raw_detail.encode('utf-8', 'replace')))


def classify_bytes(b):
    if len(b) < 3: return PROCESS_FAILED
    lo = b.lower()
    if ((b'auth' in lo and ((b'unauthorized' in lo and not (b'407' in lo and b'proxy' in lo))
                            or (b'expired' in lo and b'authority' not in lo)
                            or b'unauthenticated' in lo or b'not authenticated' in lo
                            or b'account authentication required' in lo or b'chatgpt authentication required' in lo))
            or (b'log' in lo and (b'not logged in' in lo or b'login required' in lo or b'run /login' in lo or (b'login' in lo and b'expired' in lo)))
            or b'invalid_grant' in lo or b'token revoked' in lo or b'reached its time limit' in lo
            or (b'sign in' in lo and _SIGNIN_RE.search(lo) is not None) or (b'401' in lo and _HTTP401_RE.search(lo) is not None)):
        return AUTH_REQUIRED
    if (b'time' in lo and (b'timed out' in lo or b'i/o timeout' in lo or b'request timeout' in lo)) or b'deadline exceeded' in lo:
        return TIMEOUT
    if ((b'connection ' in lo and (b'connection refused' in lo or b'connection reset' in lo or b'connection closed' in lo))
            or (b'host' in lo and (b'no such host' in lo or b'no route to host' in lo or b'could not resolve host' in lo))
            or (b'gateway' in lo and (b'502 bad gateway' in lo or b'504 gateway timeout' in lo))
            or (b'unavailable' in lo and (b'503 service unavailable' in lo or b'status = unavailable' in lo))
            or b'dial tcp' in lo or b'offline' in lo or b'unexpected eof' in lo or b'proxyconnect' in lo
            or b'network is unreachable' in lo or b'failed to lookup address' in lo or b'error sending request for url' in lo
            or ((b'dns' in lo or b'tls' in lo) and _DNSTLS_RE.search(lo) is not None)):
        return NETWORK_FAILURE
    return PROCESS_FAILED


def countdown_parts(state, now):
    if state is UNTOUCHED: return 0, 0, 0
    if state is UNKNOWN: return 1, 0, 0
    raw = (state.epoch - REFERENCE_DATE) - (now - REFERENCE_DATE)
    if not is_valid_epoch(state.epoch) or not math.isfinite(raw): return 1, 0, 0
    if raw <= 0: return 2, 0, 0
    d = int(min(max(raw, -_MAX_SAFE), _MAX_SAFE))
    day, hrs, mins = d // 86_400, (d % 86_400) // 3_600, (d % 3_600) // 60
    return (3, day, hrs) if day > 0 else (4, hrs, mins if hrs > 0 else max(mins, 1))
