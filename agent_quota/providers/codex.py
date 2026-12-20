"""Codex provider: `codex app-server --stdio` JSON-RPC session with canonical last-wins dedup."""
import math
from .. import environment, jsonvalue as J, models, process
from ..constants import CODEX_SECONDS, VERSION
from ..models import (CODEX, INVALID_RESPONSE, MAX_GROUPS_PER_PROVIDER, ProviderError, ProviderSnapshot,
                      QuotaGroup, QuotaWindow, classify_failure)
from ..text import WHITESPACES_AND_NEWLINES, canonical, trim

FOLLOW_UP = b'{"jsonrpc":"2.0","method":"initialized","params":{}}\n{"jsonrpc":"2.0","id":2,"method":"account/rateLimits/read","params":null}\n'
INITIALIZE_OK = object()


def initialize_request(client_version):
    return b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"clientInfo":{"name":' + J.escaped(models.SLUG) + b',"version":' + J.escaped(client_version) + b'},"capabilities":{}}}\n'


class CodexProvider:
    provider = CODEX
    def __init__(self, client_version=VERSION): self.client_version = client_version

    def fetch(self):
        if (resolved := environment.resolve_provider_executable(CODEX.cli_name)) is None: raise ProviderError(models.CLI_NOT_FOUND)
        env, sent = environment.provider_environment(CODEX, resolved.extra_safe_path_dirs), False

        def on_line(line, at_eof, write):
            nonlocal sent
            if (outcome := parse_jsonrpc_line(line)) is INITIALIZE_OK:
                if not sent and not at_eof: sent = True; write(FOLLOW_UP)
                return None
            return outcome

        return process.run_line_session(resolved.executable_path, ['app-server', '--stdio'], env, CODEX_SECONDS,
                                        262_144, 1_048_576, 500, initialize_request(self.client_version), on_line)


def _window(v):
    return None if J.obj(v) is None or (used := J.double(J.get(v, 'usedPercent'))) is None else (used, J.integer(J.get(v, 'windowDurationMins')), J.double(J.get(v, 'resetsAt')))


def _snapshot(v):
    return None if J.obj(v) is None else (J.string(J.get(v, 'limitId')), J.string(J.get(v, 'limitName')), _window(J.get(v, 'primary')), _window(J.get(v, 'secondary')))


def parse_jsonrpc_line(line):
    root = J.parse(line)
    if root is J.MISSING or J.get(root, 'method') is not J.MISSING or (rid := J.int64(J.get(root, 'id'))) not in (1, 2): return None
    if J.obj(error := J.get(root, 'error')) is not None:
        if (msg := J.string(J.get(error, 'message'))) is None:
            code = J.get(error, 'code'); num = J.int64(code)
            msg = 'JSON-RPC error ' + (str(num) if num is not None else (J.string(code) or 'unknown'))
        raise classify_failure(msg)
    if rid == 1: return INITIALIZE_OK
    if J.obj(result := J.get(root, 'result')) is None: raise ProviderError(INVALID_RESPONSE)
    by_id = None
    if (pairs := J.obj(J.get(result, 'rateLimitsByLimitId'))) is not None:
        by_id = dict({canonical(k): (k, s) for k, v in pairs if (s := _snapshot(v)) is not None}.values())
    return parse_rate_limits_result(_snapshot(J.get(result, 'rateLimits')), by_id)


def parse_rate_limits_result(rate_limits, by_id):
    entries = ([(k, by_id[k]) for k in sorted(by_id, key=lambda k: (k != 'codex', canonical(k)))] if by_id else
               [(rate_limits[0] if rate_limits[0] is not None else 'codex', rate_limits)] if rate_limits is not None else [])
    groups = []
    for key, (_, limit_name, primary, secondary) in entries:
        if len(groups) >= MAX_GROUPS_PER_PROVIDER: break
        windows = [QuotaWindow(period(mins, fb), rem, models.reset_state(resets, rem))
                   for dto, fb in ((primary, ('hours', 5)), (secondary, ('days', 7))) if dto is not None
                   for used, mins, resets in (dto,) for rem in ((100 - (min(max(used, 0.0), 100.0) if math.isfinite(used) else 100.0)) / 100,)]
        if windows: groups.append(QuotaGroup('Codex' if key == 'codex' else (trim(limit_name or '', WHITESPACES_AND_NEWLINES) or key), windows))
    if not groups: raise ProviderError(INVALID_RESPONSE)
    return ProviderSnapshot(groups)


def period(minutes, fallback):
    if minutes is None or minutes <= 0: return fallback
    if 290 <= minutes <= 310: return ('hours', 5)
    if 1400 <= minutes <= 1480: return ('days', 1)
    if 10000 <= minutes <= 10200: return ('days', 7)
    if minutes % 1440 == 0: return ('days', minutes // 1440)
    return ('hours', minutes // 60) if minutes % 60 == 0 else ('minutes', minutes)
