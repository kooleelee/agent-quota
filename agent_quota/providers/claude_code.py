"""Port of the 2.x Swift Tests/reference/Core/ClaudeCodeProvider.swift: `claude -p /usage` read without a model call."""
import math
import os
import re
import stat
import threading
import unicodedata

from .. import environment, models, process, tz
from .. import jsonvalue as J
from ..constants import AUTH_SECONDS, CLAUDE_SECONDS
from ..models import (AUTH_REQUIRED, CLAUDE_CODE, INVALID_RESPONSE, NETWORK_FAILURE, PAUSED, PROCESS_FAILED, TIMEOUT,
                      ProviderError, ProviderSnapshot, QuotaGroup, QuotaWindow, Scheduled, UNKNOWN, civil_from_epoch,
                      civil_to_epoch, classify_bytes, swift_date, classify_failure, find_ci, has_prefix_ci, is_digit, is_valid_epoch,
                      is_word, parse_iso8601, parse_uint, trim_range)
from ..text import WHITESPACES, WHITESPACES_AND_NEWLINES, canonical, grapheme_count, sanitize_text, swift_lower, trim

USAGE_ARGUMENTS = ['-p', '/usage', '--output-format', 'json', '--no-session-persistence', '--setting-sources', '',
                   '--strict-mcp-config', '--tools', '']
AUTH_STATUS_ARGUMENTS = ['auth', 'status', '--json']
QUIET_ENVIRONMENT = {'DISABLE_ERROR_REPORTING': '1', 'DISABLE_AUTOUPDATER': '1'}
MAX_USAGE_OUTPUT_BYTES, MAX_AUTH_OUTPUT_BYTES, MAX_USAGE_LINE_LENGTH = 262_144, 65_536, 512
MAX_UNDATED_RESET_DISTANCE = 35 * 86_400.0
LOGIN_EXPIRY_WARNING_WINDOW = 3 * 24 * 3600.0


class ModelCallDetected(Exception):
    pass


class ClaudeCodeProvider:
    provider = CLAUDE_CODE

    def __init__(self):
        self._paused = False

    def fetch(self):
        if self._paused:
            raise ProviderError(PAUSED)
        resolved = _resolve_executable()
        if resolved is None:
            raise ProviderError(models.CLI_NOT_FOUND)
        env = environment.provider_environment(CLAUDE_CODE, resolved.extra_safe_path_dirs)
        env.update(QUIET_ENVIRONMENT)
        cwd = prepared_working_directory() or '/'
        deadline = process.monotonic() + CLAUDE_SECONDS + AUTH_SECONDS
        try:
            usage = process.run_one_shot(resolved.executable_path, USAGE_ARGUMENTS, env, CLAUDE_SECONDS,
                                         MAX_USAGE_OUTPUT_BYTES, cwd=cwd)
        except process.ProcessRunnerError as error:
            raise process.provider_error(error) from None
        try:
            return parse_usage_command_output(usage.stdout, usage.stderr, usage.exit_code,
                                              stderr_truncated=usage.stderr_truncated)
        except ModelCallDetected:
            self._paused = True
            raise ProviderError(PAUSED) from None
        except ProviderError as error:
            if error.kind != PROCESS_FAILED:
                raise
            remaining = deadline - process.monotonic()
            if remaining <= 0:
                raise error
            try:
                status = process.run_one_shot(resolved.executable_path, AUTH_STATUS_ARGUMENTS, env,
                                              min(remaining, AUTH_SECONDS), MAX_AUTH_OUTPUT_BYTES, cwd=cwd)
            except process.ProcessRunnerError:
                raise error from None
            found = decode_last_json(status.stdout, lambda o: J.boolean(J.get(o, 'loggedIn')) is not None)
            if found is None or J.get(found, 'loggedIn') is not False:
                raise error
            raise ProviderError(AUTH_REQUIRED) from None


def _resolve_executable():
    resolved = environment.resolve_provider_executable(CLAUDE_CODE.cli_name)
    if resolved is None or environment.FIXTURES:
        return resolved
    return adding_node_for_legacy_install(resolved)


def adding_node_for_legacy_install(resolved):
    """The old ~/.claude/local install is a Node script: put a safe `node` on its PATH."""
    if not any(resolved.executable_path.startswith(environment.resolve_symlinks(path) + '/')
               for path in environment.legacy_fallback_paths()):
        return resolved
    node = environment.find_executable_resolved('node')
    if node is None:
        return resolved
    extra = resolved.extra_safe_path_dirs + [d for d in node.extra_safe_path_dirs if d not in resolved.extra_safe_path_dirs]
    return environment.ResolvedExecutable(resolved.executable_path, extra)


def prepared_working_directory():
    """A private, empty folder for `claude`, so it never reads the caller's project."""
    base = environment.temporary_directory()
    path = (base if base.endswith('/') else base + '/') + models.CLAUDE_DIRECTORY
    try:
        os.mkdir(path, 0o700)
    except FileExistsError:
        pass
    except OSError:
        return None
    try:
        info = os.lstat(path)
    except OSError:
        return None
    if stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077:
        return path
    return None


_DECIMAL = re.compile(r'[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?')
_HEX = re.compile(r'[+-]?0[xX](?:[0-9a-fA-F]+\.?[0-9a-fA-F]*|\.[0-9a-fA-F]+)(?:[pP][+-]?[0-9]+)?')
_SPECIAL = re.compile(r'[+-]?(?:inf|infinity|nan(?:\([0-9A-Za-z_]*\))?)', re.I)


def swift_double(text):
    """Double(String): the whole C string must be a strtod number; no leading whitespace."""
    text = text.split('\0', 1)[0]
    if not text or text[0] in ' \t\n\v\f\r':
        return None
    if _DECIMAL.fullmatch(text):
        return float(text)
    if _HEX.fullmatch(text):
        body = text.lstrip('+-')
        value = float.fromhex(body if 'p' in body.lower() else body + 'p0')
        return -value if text.startswith('-') else value
    if _SPECIAL.fullmatch(text):
        return float('nan') if text.lstrip('+-')[:1] in 'nN' else float(text)
    return None


def _is_model_call(o):
    def positive(key):
        value = J.get(o, key)
        number = J.double(value)
        if number is None and J.string(value) is not None:
            number = swift_double(trim(value, WHITESPACES))
        return (number if number is not None else 0) > 0

    command = J.string(J.get(o, 'local_command'))
    return positive('num_turns') or positive('total_cost_usd') or (command is not None and command != 'usage')


def _accept_usage(o):
    return (_is_model_call(o) or J.boolean(J.get(o, 'is_error')) is not None or J.string(J.get(o, 'result')) is not None
            or J.string(J.get(o, 'credential_expires_at')) is not None)


def parse_usage_command_output(stdout, stderr, exit_code, now=None, stderr_truncated=False):
    import time
    now = time.time() if now is None else now
    obj = decode_last_json(stdout, _accept_usage, _is_model_call)
    if obj is not None and _is_model_call(obj):
        raise ModelCallDetected()
    text = (J.string(J.get(obj, 'result')) if obj is not None else None) or ''
    is_error = obj is not None and J.get(obj, 'is_error') is True
    expires = J.string(J.get(obj, 'credential_expires_at')) if obj is not None else None
    login_expiry = parse_iso8601(expires) if expires is not None else None
    login_ended = login_expiry is not None and now >= login_expiry
    if exit_code == 0 and obj is not None and not is_error and not login_ended:
        parsed_windows, overage = parse_usage_text(text, now)
        if parsed_windows:
            return ProviderSnapshot([QuotaGroup('Claude', parsed_windows)], overage)
    raw = text.encode('utf-8')
    has_percent = _has_used_percent(raw)
    mentions_login = find_ci(raw, b'/login') >= 0 or find_ci(raw, b'auth login') >= 0
    no_data = exit_code == 0 and obj is not None and not is_error and not has_percent
    in_expiry = login_expiry is not None and now >= login_expiry - LOGIN_EXPIRY_WARNING_WINDOW
    if login_ended or (no_data and (mentions_login or in_expiry)):
        raise ProviderError(AUTH_REQUIRED)
    if exit_code == 0 and obj is not None and not is_error:
        if no_data:
            kind = classify_bytes(raw)
            raise ProviderError(kind if kind in (AUTH_REQUIRED, TIMEOUT) else NETWORK_FAILURE)
        raise ProviderError(INVALID_RESPONSE)
    detail = trim(text, WHITESPACES_AND_NEWLINES)
    if not detail:
        detail = process.safe_utf8_text(stderr, stderr_truncated)
    if not detail and obj is None:
        detail = trim(stdout.decode('utf-8', 'replace'), WHITESPACES_AND_NEWLINES)
    raise classify_failure(detail)


_SPACES = {0x202F: ' ', 0x00A0: ' ', 0x2009: ' ', 0x2007: ' '}


def _normalize_spaces(text):
    return text.translate(_SPACES)


def parse_usage_text(raw, now=None):
    """The /usage text: (windows, using overage). One window per kind; later repeats are ignored."""
    import time
    now = time.time() if now is None else now
    b = _normalize_spaces(raw).encode('utf-8')
    n, windows, overage, seen_mask, seen_other, i = len(b), [], False, 0, [], 0
    while i < n:
        newline, carriage = b.find(b'\n', i), b.find(b'\r', i)
        j = min(newline if newline >= 0 else n, carriage if carriage >= 0 else n)
        a, z = i, j
        while a < z and b[a] in (32, 9):
            a += 1
        while z > a and b[z - 1] in (32, 9):
            z -= 1
        i = j + 1
        if a >= z:
            continue
        line = b[a:z]
        if len(line) >= 26 and find_ci(line, b'contributing to your usage') >= 0:
            break
        if len(line) > MAX_USAGE_LINE_LENGTH * 3:
            continue
        if 19 <= len(line) <= 40 and _is_overage_status(line):
            overage = True
            continue
        split = _split_usage_line(line)
        if split is None:
            continue
        colon, percent, rest = split
        kind = _window_kind(line[:colon])
        if kind is None:
            continue
        bit, slug, period, caption = kind
        if bit:
            if seen_mask & bit:
                continue
            seen_mask |= bit
        else:
            if slug in seen_other:
                continue
            seen_other.append(slug)
        remaining = models.clamp_fraction((100 - min(max(percent, 0.0), 100.0)) / 100)
        resets = _resets_text(line[rest:])
        if resets is not None:
            date = _parse_reset_bytes(resets, now)
            state = Scheduled(date) if date is not None and is_valid_epoch(date) else UNKNOWN
        else:
            state = models.reset_state(None, remaining)
        windows.append(QuotaWindow(period, remaining, state, caption=caption))
    return windows, overage


def _is_overage_status(b):
    s, e = 0, len(b)
    if e > 0 and b[e - 1] in (46, 33):
        e -= 1
    if has_prefix_ci(b, s, b"you're "):
        s += 7
    elif has_prefix_ci(b, s, 'you\u2019re '.encode('utf-8')):
        s += 9
    elif has_prefix_ci(b, s, b'you are '):
        s += 8
    if has_prefix_ci(b, s, b'now '):
        s += 4
    elif has_prefix_ci(b, s, b'currently '):
        s += 10
    return e - s == 19 and has_prefix_ci(b, s, b'using your overages')


def _split_usage_line(b):
    n = len(b)
    colon = b.find(b':', 0, min(n, 241))
    if colon <= 0:
        return None
    if colon > 80 and grapheme_count(b[:colon].decode('utf-8', 'replace')) > 80:
        return None
    p = colon + 1
    while p < n and b[p] in (32, 9):
        p += 1
    start = p
    while p < n and is_digit(b[p]):
        p += 1
    if not 1 <= p - start <= 3:
        return None
    percent = float(int(b[start:p]))
    if p < n and b[p] == 46:
        p += 1
        digits, scale = 0, 0.1
        while p < n and is_digit(b[p]):
            percent += (b[p] - 48) * scale
            scale *= 0.1
            digits += 1
            p += 1
        if not 1 <= digits <= 4:
            return None
    while p < n and b[p] in (32, 9):
        p += 1
    if not (p < n and b[p] == 37):
        return None
    p += 1
    while p < n and b[p] in (32, 9):
        p += 1
    if not (p + 4 <= n and has_prefix_ci(b, p, b'used') and (p + 4 == n or not is_word(b[p + 4]))):
        return None
    return colon, percent, p + 4


def _alphanumeric(character):
    return unicodedata.category(character)[0] in 'LMN'


def _window_kind(raw):
    s, e = trim_range(raw, spaces_only=True)
    title = raw[s:e]
    if find_ci(title, b'session') >= 0:
        return 1, '', ('hours', 5), ''
    if find_ci(title, b'week') < 0:
        return None
    opening, closing = -1, -1
    for k, c in enumerate(title):
        if c == 40 and opening < 0:
            opening = k
        elif c == 41:
            closing = k
    if not (0 <= opening < closing):
        return 2, '', ('days', 7), ''
    inner = title[opening + 1:closing]
    s, e = trim_range(inner, spaces_only=True)
    if s >= e:
        return 2, '', ('days', 7), ''
    scope = inner[s:e]
    if find_ci(scope, b'all models') >= 0:
        return 2, '', ('days', 7), ''
    if find_ci(scope, b'sonnet') >= 0:
        return 4, '', ('days', 7), 'Sonnet'
    if find_ci(scope, b'opus') >= 0:
        return 8, '', ('days', 7), 'Opus'
    text = scope.decode('utf-8', 'replace')
    name = sanitize_text(text, 16)
    slug = canonical(''.join(c for c in swift_lower(sanitize_text(text, 64)) if _alphanumeric(c)))
    return (0, slug, ('days', 7), name) if name and slug else None


def _resets_text(b):
    n, i, boundary = len(b), 0, True
    while i < n:
        if boundary:
            p = i
            while p < n and b[p] in (32, 9):
                p += 1
            if p + 7 <= n and has_prefix_ci(b, p, b'resets') and b[p + 6] in (32, 9):
                vs = p + 7
                while vs < n and b[vs] in (32, 9):
                    vs += 1
                ve = vs
                while (ve < n and b[ve] != 124 and not (b[ve] == 0xC2 and ve + 1 < n and b[ve + 1] == 0xB7)
                       and not (b[ve] == 0xE2 and ve + 2 < n and b[ve + 1] == 0x80 and b[ve + 2] == 0xA2)):
                    ve += 1
                while ve > vs and b[ve - 1] in (32, 9):
                    ve -= 1
                return b[vs:ve] if vs < ve else None
        c = b[i]
        if c in (45, 124):
            boundary = True
            i += 1
        elif c == 0xC2 and i + 1 < n and b[i + 1] == 0xB7:
            boundary = True
            i += 2
        elif c == 0xE2 and i + 2 < n and b[i + 1] == 0x80 and b[i + 2] in (0xA2, 0x93):
            boundary = True
            i += 3
        else:
            boundary = False
            i += 1
    return None


_MONTHS = {b'jan': 1, b'january': 1, b'feb': 2, b'february': 2, b'mar': 3, b'march': 3, b'apr': 4, b'april': 4,
           b'may': 5, b'jun': 6, b'june': 6, b'jul': 7, b'july': 7, b'aug': 8, b'august': 8, b'sep': 9, b'sept': 9,
           b'september': 9, b'oct': 10, b'october': 10, b'nov': 11, b'november': 11, b'dec': 12, b'december': 12}


def _parse_month(b, s, e):
    if e - s > 1 and b[e - 1] == 46:
        e -= 1
    if not 3 <= e - s <= 9:
        return None
    return _MONTHS.get(b[s:e].lower())


class _Span:
    __slots__ = ('zone', 'start', 'end', 'transition', 'off_before', 'off_after', 'multi')


_span_lock = threading.Lock()
_span_cache = []


def _lookup_span(tz_bytes, now):
    key = tz_bytes or b''
    with _span_lock:
        index = -1
        for k, (cached_key, span) in enumerate(_span_cache):
            if cached_key == key:
                index = k
                if span is None:
                    return None
                if span.start + 36 * 86_400 <= now <= span.end - 36 * 86_400:
                    return span
                break
        zone = tz.lookup(key.decode('utf-8', 'replace')) if key else tz.current()
        if zone is None:
            if index < 0 and len(_span_cache) < 64:
                _span_cache.append((key, None))
            return None
        span = _Span()
        span.zone, span.start, span.end = zone, now - 80 * 86_400, now + 80 * 86_400
        t1 = zone.next_transition(span.start)
        has_t1 = t1 is not None and t1 <= span.end
        span.transition = t1 if has_t1 else math.inf
        t2 = zone.next_transition(t1 + 1) if has_t1 else None
        span.off_before = zone.offset(span.start)
        span.off_after = zone.offset(span.transition + 1) if has_t1 else span.off_before
        span.multi = t2 is not None and t2 <= span.end
        if index >= 0:
            _span_cache[index] = (key, span)
        elif len(_span_cache) < 64:
            _span_cache.append((key, span))
        return span


def parse_reset_text(raw, now=None):
    import time
    return _parse_reset_bytes(_normalize_spaces(raw).encode('utf-8'), time.time() if now is None else now)


def _parse_reset_bytes(b, now):
    """"3pm", "3:30pm (Europe/Paris)", "Jan 5, 3pm", "Jan 5 2026 at 3pm": the reset time as epoch seconds."""
    s, e = 0, len(b)
    if 10 in b or 13 in b:
        return None

    def trim_right(e):
        while e > s and b[e - 1] == 32:
            e -= 1
        return e

    while s < e and b[s] == 32:
        s += 1
    e = trim_right(e)
    tz_bytes = None
    if e > s and b[e - 1] == 41:
        opening = e - 2
        while opening >= s and b[opening] not in (40, 41):
            opening -= 1
        if not (opening >= s and b[opening] == 40):
            return None
        ts, te = opening + 1, e - 1
        while ts < te and b[ts] == 32:
            ts += 1
        while te > ts and b[te - 1] == 32:
            te -= 1
        if ts >= te:
            return None
        tz_bytes = b[ts:te]
        e = trim_right(opening)
    span = _lookup_span(tz_bytes, now)
    if span is None or e - s < 3:
        return None
    if b[e - 1] == 46:
        e -= 1
    if not (e > s and b[e - 1] in (109, 77)):
        return None
    e = trim_right(e - 1)
    if e > s and b[e - 1] == 46:
        e -= 1
    if not (e > s and b[e - 1] in (97, 112, 65, 80)):
        return None
    pm = b[e - 1] in (112, 80)
    e = trim_right(e - 1)

    def read_back(e):
        k = e
        while k > s and is_digit(b[k - 1]):
            k -= 1
        if k >= e:
            return None
        value = parse_uint(b, k, e)
        return None if value is None else (value, e - k, k)

    first = read_back(e)
    if first is None:
        return None
    v1, l1, e = first
    if e > s and b[e - 1] == 58:
        if not (l1 == 2 and v1 <= 59):
            return None
        hour = read_back(e - 1)
        if hour is None or hour[1] > 2:
            return None
        h12, minute, e = hour[0], v1, hour[2]
    else:
        if l1 > 2:
            return None
        h12, minute = v1, 0
    if not 1 <= h12 <= 12:
        return None
    h24 = h12 % 12 + (12 if pm else 0)
    e = trim_right(e)
    month = day = year = None
    if e > s:
        if b[e - 1] == 44:
            e -= 1
        elif e - s >= 3 and b[e - 3] == 32 and has_prefix_ci(b, e - 2, b'at'):
            e -= 3
        tokens, count, p = [], 0, s
        while p < e:
            while p < e and b[p] in (32, 44):
                p += 1
            start = p
            while p < e and b[p] not in (32, 44):
                p += 1
            if start < p:
                if count < 3:
                    tokens.append((start, p))
                count += 1
        if count not in (2, 3):
            return None
        month = _parse_month(b, *tokens[0])
        if month is None or not 1 <= tokens[1][1] - tokens[1][0] <= 2:
            return None
        day = parse_uint(b, *tokens[1])
        if day is None or not 1 <= day <= 31:
            return None
        if count == 3:
            if tokens[2][1] - tokens[2][0] != 4:
                return None
            year = parse_uint(b, *tokens[2])
            if year is None or year < 1:
                return None

    def visit(y, m, d, max_distance, sink):
        wall = civil_to_epoch(y, m, d, h24, minute)
        if wall is None:
            return
        if max_distance is not None and abs(float(wall - span.off_before) - now) > max_distance:
            return
        if not span.multi:
            c1, c2 = float(wall - span.off_before), float(wall - span.off_after)
            if min(c1, c2) >= span.start and max(c1, c2) <= span.end:
                if c1 < span.transition:
                    sink(c1)
                if math.isfinite(span.transition) and c2 >= span.transition:
                    sink(c2)
                return
        wall = _calendar_wall(y, m, d, h24, minute)
        first = None if wall is None else _earliest_instant(span.zone, wall)
        if first is None:
            return
        sink(first)
        if _matches(span.zone, first + 3600, wall):
            sink(first + 3600)

    now_offset = span.off_before if now < span.transition else span.off_after
    today = civil_from_epoch(math.floor(now) + now_offset)
    best = [math.nan, math.inf]

    def nearest(t):
        distance = abs(t - now)
        if distance < best[1]:
            best[0], best[1] = t, distance

    if month is not None:
        if year is not None:
            visit(year, month, day, None, nearest)
            return None if math.isnan(best[0]) else swift_date(best[0])
        for y in range(today[0] - 1, today[0] + 2):
            visit(y, month, day, 45 * 86_400.0, nearest)
        return swift_date(best[0]) if not math.isnan(best[0]) and best[1] <= MAX_UNDATED_RESET_DISTANCE else None

    def first_after_now(t):
        if t >= now and math.isnan(best[0]):
            best[0] = t

    visit(today[0], today[1], today[2], None, first_after_now)
    if not math.isnan(best[0]):
        return swift_date(best[0])
    tomorrow = civil_from_epoch(math.floor(now) + now_offset + 86_400)

    def first(t):
        if math.isnan(best[0]):
            best[0] = t

    visit(tomorrow[0], tomorrow[1], tomorrow[2], None, first)
    return None if math.isnan(best[0]) else swift_date(best[0])


def _calendar_wall(year, month, day, hour, minute):
    """Foundation's Gregorian calendar switches to the Julian calendar before 1582-10-15 and has no
    1582-10-05 … 14. Returns the wall time as seconds since 1970 on that calendar, or None."""
    if (year, month, day) >= (1582, 10, 15):
        return civil_to_epoch(year, month, day, hour, minute)
    if (year, month, day) > (1582, 10, 4) or civil_to_epoch(year, month, day, hour, minute) is None:
        return None
    if month == 2 and day == 29 and year % 4 != 0:
        return None
    a = (14 - month) // 12
    y, m = year + 4800 - a, month + 12 * a - 3
    julian_day = day + (153 * m + 2) // 5 + 365 * y + y // 4 - 32083
    return (julian_day - 2_440_588) * 86_400 + hour * 3600 + minute * 60


def _matches(zone, t, wall):
    """Calendar components of `t` in `zone` equal the wall time (to the minute, Gregorian era 1)."""
    local = math.floor(t) + zone.offset(t)
    return local - local % 60 == wall


def _earliest_instant(zone, wall):
    """Calendar.date(from:) with the former of two repeated times; None for a skipped time."""
    offsets = set()
    for probe in (wall - 2 * 86_400, wall + 2 * 86_400, wall):
        offset = zone.offset(probe)
        offsets.add(offset)
        offsets.add(zone.offset(wall - offset))
    found = sorted(t for t in (float(wall - offset) for offset in offsets) if _matches(zone, t, wall))
    return found[0] if found else None


_USED_PERCENT = re.compile(rb'[0-9][ \t]*%[ \t]*used(?![A-Za-z0-9_])', re.I)


def _has_used_percent(b):
    """hasUsedPercent: a digit, then "%" and "used" as a word, spaces and tabs allowed between."""
    return _USED_PERCENT.search(b) is not None


def decode_last_json(data, accept, prioritizing=None):
    """The last JSON object in `data` that `accept` takes: the whole output, then its lines from the
    end, then every top-level {...}. An object `prioritizing` takes wins at once."""
    last = [None]

    def take(o):
        if J.obj(o) is None or not accept(o):
            return False
        if prioritizing is None or prioritizing(o):
            last[0] = o
            return True
        if last[0] is None:
            last[0] = o
        return False

    whole = J.parse(data)
    if whole is not J.MISSING:
        if take(whole):
            return last[0]
        items = J.array(whole)
        if items is not None:
            for item in reversed(items):
                if take(item):
                    return last[0]
        if last[0] is not None:
            return last[0]
    b, end = bytes(data), len(data)
    while end > 0:
        start = max(b.rfind(b'\n', 0, end), b.rfind(b'\r', 0, end)) + 1
        s, e = start, end
        while s < e and b[s] in (32, 9):
            s += 1
        while e > s and b[e - 1] in (32, 9):
            e -= 1
        if e - s >= 3 and b[s:s + 3] == b'\xef\xbb\xbf':
            s += 3
        if e > s and b[s] == 123 and b[e - 1] == 125:
            o = J.parse(b[s:e])
            if o is not J.MISSING and take(o):
                return last[0]
        end = start - 1 if start > 0 else 0
    if last[0] is not None:
        return last[0]
    for s, e in reversed(J.scan_object_spans(b)[0]):
        o = J.parse(b[s:e])
        if o is not J.MISSING and take(o):
            return last[0]
    return last[0]
