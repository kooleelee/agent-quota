"""Antigravity provider: `agy usage --json`, Gemini groups only, fast envelope & error extraction."""
import bisect, re
from .. import environment, jsonvalue as J, models, process
from ..constants import AGY_SECONDS
from ..models import (ANTIGRAVITY, AUTH_REQUIRED, INVALID_RESPONSE, MAX_GROUPS_PER_PROVIDER, MAX_WINDOWS_PER_GROUP,
                      NETWORK_FAILURE, TIMEOUT, UNKNOWN, UNKNOWN_PERIOD, ProviderError, ProviderSnapshot, QuotaGroup,
                      QuotaWindow, classify_bytes, classify_failure, parse_iso8601)
from ..text import WHITESPACES_AND_NEWLINES, trim

_CTRL_SPACE, _RANK = bytes(range(33)), {AUTH_REQUIRED: 3, TIMEOUT: 2, NETWORK_FAILURE: 1}
_WIN_FAST = {'5h': (0, ('hours', 5)), 'daily': (1, ('days', 1)), '24h': (1, ('days', 1)), '1d': (1, ('days', 1)), 'weekly': (2, ('days', 7)), '7d': (2, ('days', 7))}
_KW_RE, _WIN_RE = re.compile(rb'"(?:command|status|error|message)"', re.I), re.compile(rb'([0-9]+)([dhm])\Z')
_SKIP_LINE_RE, _EXPLICIT_ERR_RE = re.compile(rb"(?:usage:|run '|try ')", re.I), re.compile(rb'(?:error:|failed to |fatal:|[EF][0-9]{4}[ \t])', re.I)


class AntigravityProvider:
    provider = ANTIGRAVITY

    def fetch(self):
        if (resolved := environment.resolve_provider_executable(ANTIGRAVITY.cli_name)) is None: raise ProviderError(models.CLI_NOT_FOUND)
        try: res = process.run_one_shot(resolved.executable_path, ['usage', '--json'], environment.provider_environment(ANTIGRAVITY, resolved.extra_safe_path_dirs), AGY_SECONDS, cwd=process.NEUTRAL_WORKING_DIRECTORY)
        except process.ProcessRunnerError as err: raise process.provider_error(err) from None
        if res.exit_code != 0:
            if not (detail := res.safe_stderr_text):
                out = res.stdout.decode('utf-8', 'replace'); hit = _extract_last_envelope(out.encode('utf-8'))
                detail = next((t for k in ('error', 'message', 'response') if (t := J.string(J.get(hit[0] if hit else None, k)))), None) or trim(out, WHITESPACES_AND_NEWLINES)
            raise classify_failure(extract_meaningful_error_detail(detail))
        try: return parse_usage_output(res.stdout.decode('utf-8'))
        except UnicodeDecodeError: raise ProviderError(INVALID_RESPONSE) from None


def _has_payload(v):
    return J.array(J.get(J.get(J.get(v, 'command'), 'data'), 'groups')) is not None or any(J.string(J.get(v, k)) is not None for k in ('status', 'error', 'message'))


def parse_usage_output(raw_text):
    b = raw_text.encode('utf-8').strip(_CTRL_SPACE)
    decoded = J.MISSING if not b else (d if J.obj(d := J.parse(b)) is not None else (hit[0] if (hit := _extract_last_envelope(b)) else J.MISSING))
    if decoded is J.MISSING: raise ProviderError(INVALID_RESPONSE)
    if (status := J.string(J.get(decoded, 'status'))) is not None and (st := status.encode('utf-8').strip(_CTRL_SPACE).lower()) and st != b'success':
        raise classify_failure(extract_meaningful_error_detail(next((t for k in ('error', 'message', 'response') if (t := J.string(J.get(decoded, k)))), '')))
    if not (raw_groups := J.array(J.get(J.get(J.get(decoded, 'command'), 'data'), 'groups'))): raise ProviderError(INVALID_RESPONSE)
    groups = []
    for g in raw_groups:
        if len(groups) >= MAX_GROUPS_PER_PROVIDER: break
        name, buckets = J.string(J.get(g, 'name')), J.array(J.get(g, 'buckets'))
        if name is None or not is_gemini_group_name(name) or not buckets: continue
        parsed = []
        for bkt in buckets:
            if (bid := J.string(J.get(bkt, 'id'))) is None or (frac := J.double(J.get(bkt, 'remaining_fraction'))) is None: continue
            win = J.string(J.get(bkt, 'window')); order, period = _window_meta(win); rem = models.clamp_fraction(frac)
            cap = '' if period != UNKNOWN_PERIOD else (win if win is not None else (lbl if (lbl := J.string(J.get(bkt, 'name'))) is not None else bid))
            parsed.append((order, QuotaWindow(period, rem, parse_reset_time(J.string(J.get(bkt, 'reset_time')), rem), cap)))
        if parsed: parsed.sort(key=lambda x: x[0]); groups.append(QuotaGroup(name, [w for _, w in parsed[:MAX_WINDOWS_PER_GROUP]]))
    if not groups: raise ProviderError(INVALID_RESPONSE)
    return ProviderSnapshot(groups)


def _extract_last_envelope(b):
    if len(b) < 2 or not (kw := [(m.start(), m.end()) for m in _KW_RE.finditer(b)]): return None
    kw_starts = [s for s, _ in kw]

    def has_kw(s, e):
        i = bisect.bisect_left(kw_starts, s)
        while i < len(kw) and kw[i][0] < e:
            if kw[i][1] <= e: return True
            i += 1
        return False

    def try_slice(s, e): return (v, (s, e)) if e > s + 1 and has_kw(s, e) and (v := J.parse(b[s:e])) is not J.MISSING and _has_payload(v) else None
    def scan_spans(spans): return next((h for s, e in reversed(spans) if (h := try_slice(s, e))), None)

    end = len(b)
    while end > 0 and b[end - 1] <= 32: end -= 1
    if end > 0 and b[end - 1] == 125:
        ls = max(b.rfind(b'\n', 0, end - 1), b.rfind(b'\r', 0, end - 1)) + 1
        while ls < end and b[ls] <= 32: ls += 1
        if ls < end and b[ls] == 123 and (hit := try_slice(ls, end)): return hit
    spans, depth = J.scan_object_spans(b)
    if depth == 0 and (hit := scan_spans(spans)): return hit
    max_budget, attempts, decoded, close_tries, close_scan = 4 << 20, 0, 0, 0, b.rfind(b'}')
    while close_scan >= 0 and close_tries < 16 and attempts < 512 and decoded <= max_budget:
        close_tries += 1; open_scan = b.rfind(b'{', 0, close_scan)
        while open_scan >= 0 and attempts < 512 and decoded <= max_budget:
            attempts += 1
            if has_kw(open_scan, close_scan + 1):
                if (decoded := decoded + close_scan + 1 - open_scan) > max_budget: break
                if (hit := try_slice(open_scan, close_scan + 1)): return hit
            open_scan = b.rfind(b'{', 0, open_scan)
        close_scan = b.rfind(b'}', 0, close_scan)
    return scan_spans(spans) if depth > 0 else None


def extract_last_json_object(text):
    b = text.encode('utf-8')
    return None if (hit := _extract_last_envelope(b)) is None else b[hit[1][0]:hit[1][1]].decode('utf-8', 'replace')


def _window_meta(window):
    if window is None: return 3, UNKNOWN_PERIOD
    if (fast := _WIN_FAST.get(window)) is not None: return fast
    sub = window.encode('utf-8').strip(_CTRL_SPACE).lower()
    if sub in (b'daily', b'24h'): return 1, ('days', 1)
    if sub == b'weekly': return 2, ('days', 7)
    if (m := _WIN_RE.fullmatch(sub)) is None or not (0 < (val := int(m.group(1))) < (1 << 63)): return 3, UNKNOWN_PERIOD
    u = m.group(2)
    return ((1 if val == 1 else 2 if val == 7 else 3), ('days', val)) if u == b'd' else (((0 if val == 5 else 3), ('hours', val)) if u == b'h' else (3, ('minutes', val)))


def is_gemini_group_name(name): lo = name.encode('utf-8').lower(); return b'gemini' in lo and b'claude' not in lo and b'gpt' not in lo


def extract_meaningful_error_detail(raw):
    b = raw.encode('utf-8', 'replace').strip(_CTRL_SPACE)
    if len(b) <= 240: return b.decode('utf-8', 'replace')
    lo = b.lower()
    target = _RANK.get(classify_bytes(b), 0) if (b'authority' not in lo and not (b'407' in lo and b'proxy' in lo)) else -1
    best = explicit = last = None; best_rank = 0
    for ln in reversed(b.splitlines()):
        if not (s := ln.strip(b' \t')) or _SKIP_LINE_RE.match(s) is not None: continue
        if last is None: last = s
        if target != 0:
            if (r := _RANK.get(classify_bytes(s), 0)) == target: return s.decode('utf-8', 'replace')
            if r > best_rank: best_rank, best = r, s
        if explicit is None and _EXPLICIT_ERR_RE.match(s) is not None: explicit = s
    return (best or explicit or last or b[-280:]).decode('utf-8', 'replace')


def parse_reset_time(raw, remaining_fraction):
    if raw is None or not raw.encode('utf-8').strip(_CTRL_SPACE): return models.reset_state(None, remaining_fraction)
    return UNKNOWN if (epoch := parse_iso8601(raw)) is None else models.reset_state(epoch, remaining_fraction)
