"""Claude Code provider: `claude -p /usage` with fail-closed model-call guard and DST-safe reset parsing."""
import math, os, re, stat, threading, time, unicodedata
from .. import environment, jsonvalue as J, models, process, tz
from ..constants import AUTH_SECONDS, CLAUDE_SECONDS
from ..models import (AUTH_REQUIRED, CLAUDE_CODE, INVALID_RESPONSE, NETWORK_FAILURE, PAUSED, PROCESS_FAILED, TIMEOUT,
                      ProviderError, ProviderSnapshot, QuotaGroup, QuotaWindow, Scheduled, UNKNOWN, civil_from_epoch,
                      civil_to_epoch, classify_bytes, classify_failure, is_valid_epoch, parse_iso8601, swift_date)
from ..text import WHITESPACES, WHITESPACES_AND_NEWLINES, canonical, grapheme_count, sanitize_text, swift_lower, trim

USAGE_ARGUMENTS = ['-p', '/usage', '--output-format', 'json', '--no-session-persistence', '--setting-sources', '', '--strict-mcp-config', '--tools', '']
AUTH_STATUS_ARGUMENTS, QUIET_ENVIRONMENT = ['auth', 'status', '--json'], {'DISABLE_ERROR_REPORTING': '1', 'DISABLE_AUTOUPDATER': '1'}
MAX_USAGE_OUTPUT_BYTES, MAX_AUTH_OUTPUT_BYTES, MAX_USAGE_LINE_LENGTH = 262_144, 65_536, 512
MAX_UNDATED_RESET_DISTANCE, LOGIN_EXPIRY_WARNING_WINDOW = 35 * 86_400.0, 3 * 24 * 3600.0
_DECIMAL, _HEX = re.compile(r'[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?'), re.compile(r'[+-]?0[xX](?:[0-9a-fA-F]+\.?[0-9a-fA-F]*|\.[0-9a-fA-F]+)(?:[pP][+-]?[0-9]+)?')
_SPECIAL, _SPACES = re.compile(r'[+-]?(?:inf|infinity|nan(?:\([0-9A-Za-z_]*\))?)', re.I), {0x202F: ' ', 0x00A0: ' ', 0x2009: ' ', 0x2007: ' '}
_OVERAGE_RE = re.compile(rb"(?:you(?:'|\xe2\x80\x99| a)re )?(?:now |currently )?using your overages[.!]?\Z", re.I)
_USAGE_LINE_RE = re.compile(rb'([^:]{1,240}):[ \t]*([0-9]{1,3})(?:\.([0-9]{1,4}))?[ \t]*%[ \t]*used(?![A-Za-z0-9_])', re.I)
_RESETS_RE = re.compile(rb'(?:^|[-\|]|\xc2\xb7|\xe2\x80[\xa2\x93])[ \t]*resets[ \t]+(.*?)(?=\Z|\||\xc2\xb7|\xe2\x80\xa2)', re.I)
_TIME_TAIL_RE, _USED_PERCENT_RE = re.compile(rb'(?<![0-9:])([0-9]{1,2})(?::([0-9]{2}))? *([ap])\.? *m\.?\Z', re.I), re.compile(rb'[0-9][ \t]*%[ \t]*used(?![A-Za-z0-9_])', re.I)
_MONTHS = {b'jan': 1, b'january': 1, b'feb': 2, b'february': 2, b'mar': 3, b'march': 3, b'apr': 4, b'april': 4,
           b'may': 5, b'jun': 6, b'june': 6, b'jul': 7, b'july': 7, b'aug': 8, b'august': 8, b'sep': 9, b'sept': 9,
           b'september': 9, b'oct': 10, b'october': 10, b'nov': 11, b'november': 11, b'dec': 12, b'december': 12}
_span_lock, _span_cache, _bad_tz_cache = threading.Lock(), {}, set()


class ModelCallDetected(Exception): pass


class ClaudeCodeProvider:
    provider = CLAUDE_CODE
    def __init__(self): self._paused, self._lock = False, threading.Lock()

    def fetch(self):
        with self._lock:
            if self._paused: raise ProviderError(PAUSED)
        resolved = environment.resolve_provider_executable(CLAUDE_CODE.cli_name)
        if resolved is not None and not environment.FIXTURES: resolved = adding_node_for_legacy_install(resolved)
        if resolved is None: raise ProviderError(models.CLI_NOT_FOUND)
        env = {**environment.provider_environment(CLAUDE_CODE, resolved.extra_safe_path_dirs), **QUIET_ENVIRONMENT}
        cwd, deadline = prepared_working_directory() or '/', process.monotonic() + CLAUDE_SECONDS + AUTH_SECONDS
        try: usage = process.run_one_shot(resolved.executable_path, USAGE_ARGUMENTS, env, CLAUDE_SECONDS, MAX_USAGE_OUTPUT_BYTES, cwd=cwd)
        except process.ProcessRunnerError as err: raise process.provider_error(err) from None
        try: return parse_usage_command_output(usage.stdout, usage.stderr, usage.exit_code, stderr_truncated=usage.stderr_truncated)
        except ModelCallDetected:
            with self._lock: self._paused = True
            raise ProviderError(PAUSED) from None
        except ProviderError as err:
            if err.kind != PROCESS_FAILED or (rem := deadline - process.monotonic()) <= 0: raise
            try: status = process.run_one_shot(resolved.executable_path, AUTH_STATUS_ARGUMENTS, env, min(rem, AUTH_SECONDS), MAX_AUTH_OUTPUT_BYTES, cwd=cwd)
            except process.ProcessRunnerError: raise err from None
            if J.get(decode_last_json(status.stdout, lambda o: J.boolean(J.get(o, 'loggedIn')) is not None), 'loggedIn') is not False: raise err
            raise ProviderError(AUTH_REQUIRED) from None


def adding_node_for_legacy_install(resolved):
    if not any(resolved.executable_path.startswith(environment.resolve_symlinks(p) + '/') for p in environment.legacy_fallback_paths()) or (node := environment.find_executable_resolved('node')) is None: return resolved
    return environment.ResolvedExecutable(resolved.executable_path, resolved.extra_safe_path_dirs + [d for d in node.extra_safe_path_dirs if d not in resolved.extra_safe_path_dirs])


def prepared_working_directory():
    path = environment.temporary_directory().rstrip('/') + '/' + models.CLAUDE_DIRECTORY
    try: os.mkdir(path, 0o700)
    except FileExistsError: pass
    except OSError: return None
    try: info = os.lstat(path)
    except OSError: return None
    return path if stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077 else None


def swift_double(text):
    if not (text := text.split('\0', 1)[0]) or text[0] in ' \t\n\v\f\r': return None
    if _DECIMAL.fullmatch(text): return float(text)
    if _HEX.fullmatch(text):
        body = text.lstrip('+-'); val = float.fromhex(body if 'p' in body.lower() else body + 'p0')
        return -val if text.startswith('-') else val
    return (float('nan') if text.lstrip('+-')[:1] in 'nN' else float(text)) if _SPECIAL.fullmatch(text) else None


def _is_model_call(o):
    for key in ('num_turns', 'total_cost_usd'):
        val = J.get(o, key)
        if (num := J.double(val) if J.string(val) is None else swift_double(trim(val, WHITESPACES))) is not None and num > 0: return True
    return (cmd := J.string(J.get(o, 'local_command'))) is not None and cmd != 'usage'
def _accept_usage(o):
    return _is_model_call(o) or J.boolean(J.get(o, 'is_error')) is not None or J.string(J.get(o, 'result')) is not None or J.string(J.get(o, 'credential_expires_at')) is not None


def parse_usage_command_output(stdout, stderr, exit_code, now=None, stderr_truncated=False):
    now = time.time() if now is None else now
    if (obj := decode_last_json(stdout, _accept_usage, _is_model_call)) is not None and _is_model_call(obj): raise ModelCallDetected()
    text, is_error = J.string(J.get(obj, 'result')) or '', J.get(obj, 'is_error') is True
    login_expiry = parse_iso8601(exp) if (exp := J.string(J.get(obj, 'credential_expires_at'))) is not None else None
    login_ended = login_expiry is not None and now >= login_expiry
    ok_obj = exit_code == 0 and obj is not None and not is_error
    if ok_obj and not login_ended and (parsed := parse_usage_text(text, now))[0]: return ProviderSnapshot([QuotaGroup('Claude', parsed[0])], parsed[1])
    raw = text.encode('utf-8'); lo = raw.lower(); no_data = ok_obj and _USED_PERCENT_RE.search(raw) is None
    if login_ended or (no_data and (b'/login' in lo or b'auth login' in lo or (login_expiry is not None and now >= login_expiry - LOGIN_EXPIRY_WARNING_WINDOW))): raise ProviderError(AUTH_REQUIRED)
    if ok_obj: raise ProviderError((k if (k := classify_bytes(raw)) in (AUTH_REQUIRED, TIMEOUT) else NETWORK_FAILURE) if no_data else INVALID_RESPONSE)
    detail = trim(text, WHITESPACES_AND_NEWLINES) or process.safe_utf8_text(stderr, stderr_truncated)
    raise classify_failure(detail if detail or obj is not None else trim(stdout.decode('utf-8', 'replace'), WHITESPACES_AND_NEWLINES))


def parse_usage_text(raw, now=None):
    now, windows, overage, seen = time.time() if now is None else now, [], False, set()
    src = raw if raw.isascii() else raw.translate(_SPACES)
    for seg in src.encode('utf-8').splitlines():
        if not (line := seg.strip(b' \t')): continue
        if len(line) >= 26 and b'contributing to your usage' in line.lower(): break
        if len(line) > MAX_USAGE_LINE_LENGTH * 3: continue
        if 19 <= len(line) <= 40 and _OVERAGE_RE.fullmatch(line) is not None: overage = True; continue
        if (m := _USAGE_LINE_RE.match(line)) is None: continue
        head = m.group(1)
        if (len(head) > 80 and grapheme_count(head.decode('utf-8', 'replace')) > 80) or (kind := _window_kind(head)) is None: continue
        key, period, caption = kind
        if key in seen: continue
        seen.add(key); pct, scale = float(int(m.group(2))), 0.1
        for d in (m.group(3) or b''): pct += (d - 48) * scale; scale *= 0.1
        rem = models.clamp_fraction((100 - min(max(pct, 0.0), 100.0)) / 100)
        resets = rm.group(1).strip(b' \t') if (rm := _RESETS_RE.search(line[m.end():])) is not None else b''
        state = (Scheduled(date) if (date := _parse_reset_bytes(resets, now)) is not None and is_valid_epoch(date) else UNKNOWN) if resets else models.reset_state(None, rem)
        windows.append(QuotaWindow(period, rem, state, caption=caption))
    return windows, overage


def _window_kind(raw):
    title = raw.strip(b' \t'); lo = title.lower()
    if b'session' in lo: return 'session', ('hours', 5), ''
    if b'week' not in lo: return None
    op, cl = title.find(b'('), title.rfind(b')')
    if not (0 <= op < cl) or not (scope := title[op + 1:cl].strip(b' \t')) or b'all models' in (slo := scope.lower()): return 'week', ('days', 7), ''
    if b'sonnet' in slo: return 'sonnet', ('days', 7), 'Sonnet'
    if b'opus' in slo: return 'opus', ('days', 7), 'Opus'
    text = scope.decode('utf-8', 'replace'); name = sanitize_text(text, 16)
    slug = canonical(''.join(c for c in swift_lower(sanitize_text(text, 64)) if unicodedata.category(c)[0] in 'LMN'))
    return (('other', slug), ('days', 7), name) if name and slug else None


def _lookup_span(tz_bytes, now):
    key = tz_bytes or b''
    with _span_lock:
        if key in _bad_tz_cache: return None
        if (sp := _span_cache.get(key)) is not None and sp[1] + 36 * 86_400 <= now <= sp[2] - 36 * 86_400: return sp
        if (zone := tz.lookup(key.decode('utf-8', 'replace')) if key else tz.current()) is None:
            if len(_bad_tz_cache) >= 64: _bad_tz_cache.clear()
            _bad_tz_cache.add(key); return None
        start, end = now - 80 * 86_400, now + 80 * 86_400
        t1 = zone.next_transition(start); has_t1 = t1 is not None and t1 <= end; trans = t1 if has_t1 else math.inf
        t2, ob = (zone.next_transition(t1 + 1) if has_t1 else None), zone.offset(start)
        sp = (zone, start, end, trans, ob, zone.offset(trans + 1) if has_t1 else ob, t2 is not None and t2 <= end)
        if key not in _span_cache and len(_span_cache) >= 64: _span_cache.pop(next(iter(_span_cache)))
        _span_cache[key] = sp; return sp


def parse_reset_text(raw, now=None): return _parse_reset_bytes((raw if raw.isascii() else raw.translate(_SPACES)).encode('utf-8'), time.time() if now is None else now)


def _parse_reset_bytes(b, now):
    if 10 in b or 13 in b: return None
    b, tz_bytes = b.strip(b' '), None
    if b.endswith(b')'):
        op = b.rfind(b'(', 0, len(b) - 1)
        if op < 0 or b')' in b[op + 1:-1] or not (tz_bytes := b[op + 1:-1].strip(b' ')): return None
        b = b[:op].rstrip(b' ')
    if (sp := _lookup_span(tz_bytes, now)) is None or len(b) < 3 or (m := _TIME_TAIL_RE.search(b)) is None: return None
    h12, minute = int(m.group(1)), int(m.group(2)) if m.group(2) else 0
    if not (1 <= h12 <= 12 and minute <= 59): return None
    h24, prefix, month, day, year = h12 % 12 + (12 if m.group(3) in (b'p', b'P') else 0), b[:m.start()].rstrip(b' '), None, None, None
    if prefix:
        if prefix.endswith(b','): prefix = prefix[:-1]
        elif len(prefix) >= 3 and prefix[-3] == 32 and prefix[-2:].lower() == b'at': prefix = prefix[:-3]
        if len(toks := [t for t in prefix.replace(b',', b' ').split(b' ') if t]) not in (2, 3): return None
        mt = toks[0][:-1] if len(toks[0]) > 1 and toks[0].endswith(b'.') else toks[0]
        month = _MONTHS.get(mt.lower()) if 3 <= len(mt) <= 9 else None
        if month is None or not (1 <= len(toks[1]) <= 2 and toks[1].isdigit()) or not 1 <= (day := int(toks[1])) <= 31: return None
        if len(toks) == 3 and (len(toks[2]) != 4 or not toks[2].isdigit() or (year := int(toks[2])) < 1): return None
    zone, sp_start, sp_end, trans, off_b, off_a, multi = sp

    def instants(y, mo, d, max_dist=None):
        if (wall := civil_to_epoch(y, mo, d, h24, minute)) is None: return []
        if max_dist is not None and abs(float(wall - off_b) - now) > max_dist: return []
        if not multi:
            c1, c2 = float(wall - off_b), float(wall - off_a)
            if min(c1, c2) >= sp_start and max(c1, c2) <= sp_end:
                return [c for c, ok in ((c1, c1 < trans), (c2, math.isfinite(trans) and c2 >= trans)) if ok]
        return _all_instants(zone, cw) if (cw := _calendar_wall(y, mo, d, h24, minute)) is not None else []

    now_off = zone.offset(now) if multi else (off_b if now < trans else off_a)
    today = civil_from_epoch(math.floor(now) + now_off)
    if month is not None:
        cands = instants(year, month, day) if year is not None else [t for y in range(today[0] - 1, today[0] + 2) for t in instants(y, month, day, 45 * 86_400.0)]
        if not cands: return None
        pick = min(cands, key=lambda t: abs(t - now))
        return swift_date(pick) if year is not None or abs(pick - now) <= MAX_UNDATED_RESET_DISTANCE else None
    if (hit := next((t for t in instants(*today) if t >= now), None)) is not None: return swift_date(hit)
    tmrw = instants(*civil_from_epoch(math.floor(now) + now_off + 86_400))
    return swift_date(tmrw[0]) if tmrw else None


def _calendar_wall(year, month, day, hour, minute):
    if (year, month, day) >= (1582, 10, 15): return civil_to_epoch(year, month, day, hour, minute)
    if (year, month, day) > (1582, 10, 4) or civil_to_epoch(year, month, day, hour, minute) is None: return None
    a = (14 - month) // 12; y, m = year + 4800 - a, month + 12 * a - 3
    return (day + (153 * m + 2) // 5 + 365 * y + y // 4 - 2_472_671) * 86_400 + hour * 3600 + minute * 60
def _all_instants(zone, wall):
    offsets = set()
    for probe in (wall - 2 * 86_400, wall + 2 * 86_400, wall, wall - 7200, wall + 7200):
        off = zone.offset(probe); offsets.add(off); offsets.add(zone.offset(wall - off))
    return sorted(t for off in offsets if ((t := float(wall - off)) or True) and ((loc := math.floor(t) + zone.offset(t)) - loc % 60 == wall))


def decode_last_json(data, accept, prioritizing=None):
    last, hit_prio = [None], [False]

    def take(o):
        if J.obj(o) is None or not accept(o): return False
        if prioritizing is None or prioritizing(o): last[0], hit_prio[0] = o, True; return True
        if last[0] is None: last[0] = o
        return False

    if (whole := J.parse(data)) is not J.MISSING:
        if take(whole): return last[0]
        for item in reversed(J.array(whole) or ()):
            if take(item): return last[0]
        if last[0] is not None: return last[0]
    b, end = bytes(data), len(data)
    while end > 0:
        start = max(b.rfind(b'\n', 0, end), b.rfind(b'\r', 0, end)) + 1
        sub = b[start:end].strip(b' \t')
        if sub.startswith(b'\xef\xbb\xbf'): sub = sub[3:]
        if sub.startswith(b'{') and sub.endswith(b'}') and (o := J.parse(sub)) is not J.MISSING and take(o): return last[0]
        end = start - 1 if start > 0 else 0
    if last[0] is not None and (prioritizing is None or hit_prio[0]): return last[0]
    for s, e in reversed(J.scan_object_spans(b)[0]):
        if (o := J.parse(b[s:e])) is not J.MISSING and take(o): return last[0]
    return last[0]
