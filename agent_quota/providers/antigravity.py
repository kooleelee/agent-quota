"""Port of the 2.x Swift Tests/reference/Core/AntigravityProvider.swift: `agy usage --json`, Gemini groups only."""
import bisect

from .. import environment, models, process
from .. import jsonvalue as J
from ..constants import AGY_SECONDS
from ..models import (ANTIGRAVITY, AUTH_REQUIRED, INVALID_RESPONSE, MAX_GROUPS_PER_PROVIDER, MAX_WINDOWS_PER_GROUP,
                      NETWORK_FAILURE, TIMEOUT, UNKNOWN, UNKNOWN_PERIOD, ProviderError, ProviderSnapshot, QuotaGroup,
                      QuotaWindow, classify_bytes, classify_failure, find_ci, has_prefix_ci, is_digit, parse_iso8601,
                      parse_uint, trim_range)
from ..text import WHITESPACES_AND_NEWLINES, trim


class AntigravityProvider:
    provider = ANTIGRAVITY

    def fetch(self):
        resolved = environment.resolve_provider_executable(ANTIGRAVITY.cli_name)
        if resolved is None:
            raise ProviderError(models.CLI_NOT_FOUND)
        env = environment.provider_environment(ANTIGRAVITY, resolved.extra_safe_path_dirs)
        try:
            result = process.run_one_shot(resolved.executable_path, ['usage', '--json'], env, AGY_SECONDS,
                                          cwd=process.NEUTRAL_WORKING_DIRECTORY)
        except process.ProcessRunnerError as error:
            raise process.provider_error(error) from None
        if result.exit_code != 0:
            detail = result.safe_stderr_text
            if not detail:
                out = result.stdout.decode('utf-8', 'replace')
                hit = _extract_last_envelope(out.encode('utf-8'))
                found = _failure_detail(hit[0]) if hit is not None else None
                detail = found if found is not None else trim(out, WHITESPACES_AND_NEWLINES)
            raise classify_failure(extract_meaningful_error_detail(detail))
        try:
            text = result.stdout.decode('utf-8')
        except UnicodeDecodeError:
            raise ProviderError(INVALID_RESPONSE) from None
        return parse_usage_output(text)


def _has_payload(v):
    groups = J.get(J.get(J.get(v, 'command'), 'data'), 'groups')
    return (J.array(groups) is not None or J.string(J.get(v, 'status')) is not None
            or J.string(J.get(v, 'error')) is not None or J.string(J.get(v, 'message')) is not None)


def _failure_detail(v):
    for key in ('error', 'message', 'response'):
        text = J.string(J.get(v, key))
        if text:
            return text
    return None


def parse_usage_output(raw_text):
    b = raw_text.encode('utf-8')
    s, e = trim_range(b)
    decoded = J.MISSING
    if s < e:
        direct = J.parse(b[s:e])
        if J.obj(direct) is not None:
            decoded = direct
        else:
            hit = _extract_last_envelope(b[s:e])
            if hit is not None:
                decoded = hit[0]
    if decoded is J.MISSING:
        raise ProviderError(INVALID_RESPONSE)
    status = J.string(J.get(decoded, 'status'))
    if status is not None:
        sb = status.encode('utf-8')
        ss, se = trim_range(sb)
        if ss < se and not (se - ss == 7 and has_prefix_ci(sb, ss, b'success')):
            raise classify_failure(extract_meaningful_error_detail(_failure_detail(decoded) or ''))
    raw_groups = J.array(J.get(J.get(J.get(decoded, 'command'), 'data'), 'groups'))
    if not raw_groups:
        raise ProviderError(INVALID_RESPONSE)
    groups = []
    for g in raw_groups:
        if len(groups) >= MAX_GROUPS_PER_PROVIDER:
            break
        name = J.string(J.get(g, 'name'))
        buckets = J.array(J.get(g, 'buckets'))
        if name is None or not is_gemini_group_name(name) or not buckets:
            continue
        parsed = []
        for bucket in buckets:
            bucket_id = J.string(J.get(bucket, 'id'))
            fraction = J.double(J.get(bucket, 'remaining_fraction'))
            if bucket_id is None or fraction is None:
                continue
            window = J.string(J.get(bucket, 'window'))
            order, period = _window_meta(window)
            remaining = models.clamp_fraction(fraction)
            caption = ''
            if period == UNKNOWN_PERIOD:
                label = J.string(J.get(bucket, 'name'))
                caption = window if window is not None else (label if label is not None else bucket_id)
            parsed.append((order, QuotaWindow(period, remaining, parse_reset_time(J.string(J.get(bucket, 'reset_time')),
                                                                                  remaining), caption=caption)))
        if not parsed:
            continue
        parsed.sort(key=lambda item: item[0])
        groups.append(QuotaGroup(name, [w for _, w in parsed[:MAX_WINDOWS_PER_GROUP]]))
    if not groups:
        raise ProviderError(INVALID_RESPONSE)
    return ProviderSnapshot(groups)


_KEYWORDS = (b'"command"', b'"status"', b'"error"', b'"message"')


class _Keywords:
    """hasKW for many slices of one buffer: where each keyword occurs, found once."""

    def __init__(self, b):
        lo = b.lower()
        self.positions = []
        for keyword in _KEYWORDS:
            found, i = [], lo.find(keyword)
            while i >= 0:
                found.append(i)
                i = lo.find(keyword, i + 1)
            self.positions.append((keyword, found))

    def within(self, s, e):
        for keyword, found in self.positions:
            i = bisect.bisect_left(found, s)
            if i < len(found) and found[i] + len(keyword) <= e:
                return True
        return False


def _extract_last_envelope(b):
    """The last JSON object with a payload: the last line, then whole top-level objects, then a
    bounded scan of brace pairs from the end."""
    n = len(b)
    if n < 2:
        return None
    keywords = _Keywords(b)

    def try_slice(s, e):
        if not (e > s + 1) or not keywords.within(s, e):
            return None
        v = J.parse(b[s:e])
        return (v, (s, e)) if v is not J.MISSING and _has_payload(v) else None

    end = n
    while end > 0 and b[end - 1] <= 32:
        end -= 1
    if end > 0 and b[end - 1] == 125:
        ls = max(b.rfind(b'\n', 0, end - 1), b.rfind(b'\r', 0, end - 1)) + 1
        while ls < end and b[ls] <= 32:
            ls += 1
        if ls < end and b[ls] == 123:
            hit = try_slice(ls, end)
            if hit:
                return hit
    spans, depth = J.scan_object_spans(b)
    if depth == 0:
        for s, e in reversed(spans):
            hit = try_slice(s, e)
            if hit:
                return hit
    max_budget, attempts, decoded, close_tries = 4 * 1024 * 1024, 0, 0, 0
    close_scan = b.rfind(b'}')
    while close_scan >= 0 and close_tries < 16 and attempts < 512 and decoded <= max_budget:
        close_tries += 1
        open_scan = b.rfind(b'{', 0, close_scan)
        while open_scan >= 0 and attempts < 512 and decoded <= max_budget:
            attempts += 1
            if keywords.within(open_scan, close_scan + 1):
                decoded += close_scan + 1 - open_scan
                if decoded > max_budget:
                    break
                hit = try_slice(open_scan, close_scan + 1)
                if hit:
                    return hit
            open_scan = b.rfind(b'{', 0, open_scan)
        close_scan = b.rfind(b'}', 0, close_scan)
    if depth > 0:
        for s, e in reversed(spans):
            hit = try_slice(s, e)
            if hit:
                return hit
    return None


def extract_last_json_object(text):
    b = text.encode('utf-8')
    hit = _extract_last_envelope(b)
    return None if hit is None else b[hit[1][0]:hit[1][1]].decode('utf-8', 'replace')


def _window_meta(window):
    if window is None:
        return 3, UNKNOWN_PERIOD
    b = window.encode('utf-8')
    s, e = trim_range(b)
    length = e - s
    if length <= 0:
        return 3, UNKNOWN_PERIOD
    if (length == 5 and has_prefix_ci(b, s, b'daily')) or (length == 3 and has_prefix_ci(b, s, b'24h')):
        return 1, ('days', 1)
    if length == 6 and has_prefix_ci(b, s, b'weekly'):
        return 2, ('days', 7)
    value = parse_uint(b, s, e - 1) if length >= 2 else None
    if not value:
        return 3, UNKNOWN_PERIOD
    unit = b[e - 1] | 32 if 65 <= b[e - 1] <= 90 else b[e - 1]
    if unit == 100:
        return (1 if value == 1 else (2 if value == 7 else 3)), ('days', value)
    if unit == 104:
        return (0 if value == 5 else 3), ('hours', value)
    if unit == 109:
        return 3, ('minutes', value)
    return 3, UNKNOWN_PERIOD


def is_gemini_group_name(name):
    b = name.encode('utf-8')
    return find_ci(b, b'gemini') >= 0 and find_ci(b, b'claude') < 0 and find_ci(b, b'gpt') < 0


def extract_meaningful_error_detail(raw):
    """Long CLI output: the line that names the problem (sign-in over timeout over network), else an
    explicit error line, else the last line, else the last 280 bytes."""
    b = raw.encode('utf-8', 'replace')
    s, e = trim_range(b)
    if e - s <= 240:
        return b[s:e].decode('utf-8', 'replace')
    best, best_rank, explicit, last, i = None, 0, None, None, s
    while i < e:
        newline, carriage = b.find(b'\n', i, e), b.find(b'\r', i, e)
        j = min(newline if newline >= 0 else e, carriage if carriage >= 0 else e)
        a, z = i, j
        while a < z and b[a] in (32, 9):
            a += 1
        while z > a and b[z - 1] in (32, 9):
            z -= 1
        i = j + 1
        if a >= z:
            continue
        sub = b[a:z]
        if has_prefix_ci(sub, 0, b'usage:') or has_prefix_ci(sub, 0, b"run '") or has_prefix_ci(sub, 0, b"try '"):
            continue
        last = (a, z)
        kind = classify_bytes(sub)
        rank = 3 if kind == AUTH_REQUIRED else (2 if kind == TIMEOUT else (1 if kind == NETWORK_FAILURE else 0))
        if rank >= best_rank and rank > 0:
            best_rank, best = rank, (a, z)
        if best is None and (has_prefix_ci(sub, 0, b'error:') or has_prefix_ci(sub, 0, b'failed to ')
                             or has_prefix_ci(sub, 0, b'fatal:')
                             or (len(sub) >= 6 and sub[0] in (69, 70) and all(is_digit(c) for c in sub[1:5])
                                 and sub[5] in (32, 9))):
            explicit = (a, z)
    pick = best or explicit or last or (max(s, e - 280), e)
    return b[pick[0]:pick[1]].decode('utf-8', 'replace')


def parse_reset_time(raw, remaining_fraction):
    if raw is None or not any(c > 32 for c in raw.encode('utf-8')):
        return models.reset_state(None, remaining_fraction)
    epoch = parse_iso8601(raw)
    return UNKNOWN if epoch is None else models.reset_state(epoch, remaining_fraction)
