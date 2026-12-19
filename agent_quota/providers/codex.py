"""Port of the 2.x Swift Tests/reference/Core/CodexProvider.swift: one `codex app-server --stdio` JSON-RPC session."""
import math

from .. import environment, models, process
from .. import jsonvalue as J
from ..constants import CODEX_SECONDS, VERSION
from ..models import (CODEX, INVALID_RESPONSE, MAX_GROUPS_PER_PROVIDER, ProviderError, ProviderSnapshot, QuotaGroup,
                      QuotaWindow, classify_failure)
from ..text import WHITESPACES_AND_NEWLINES, canonical, trim

FOLLOW_UP = (b'{"jsonrpc":"2.0","method":"initialized","params":{}}\n'
             b'{"jsonrpc":"2.0","id":2,"method":"account/rateLimits/read","params":null}\n')
INITIALIZE_OK = object()


def initialize_request(client_version):
    return (b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"clientInfo":{"name":' + J.escaped(models.SLUG)
            + b',"version":' + J.escaped(client_version) + b'},"capabilities":{}}}\n')


class CodexProvider:
    provider = CODEX

    def __init__(self, client_version=VERSION):
        self.client_version = client_version

    def fetch(self):
        resolved = environment.resolve_provider_executable(CODEX.cli_name)
        if resolved is None:
            raise ProviderError(models.CLI_NOT_FOUND)
        env = environment.provider_environment(CODEX, resolved.extra_safe_path_dirs)
        sent = [False]

        def on_line(line, at_eof, write):
            outcome = parse_jsonrpc_line(line)
            if outcome is INITIALIZE_OK:
                if not sent[0] and not at_eof:
                    sent[0] = True
                    write(FOLLOW_UP)
                return None
            return outcome

        return process.run_line_session(resolved.executable_path, ['app-server', '--stdio'], env, CODEX_SECONDS,
                                        262_144, 1_048_576, 500, initialize_request(self.client_version), on_line)


def _window(value):
    if J.obj(value) is None:
        return None
    used = J.double(J.get(value, 'usedPercent'))
    if used is None:
        return None
    return used, J.integer(J.get(value, 'windowDurationMins')), J.double(J.get(value, 'resetsAt'))


def _snapshot(value):
    if J.obj(value) is None:
        return None
    return (J.string(J.get(value, 'limitId')), J.string(J.get(value, 'limitName')),
            _window(J.get(value, 'primary')), _window(J.get(value, 'secondary')))


def parse_jsonrpc_line(line):
    """None for lines to skip, INITIALIZE_OK, or the ProviderSnapshot; raises ProviderError."""
    root = J.parse(line)
    if root is J.MISSING or J.get(root, 'method') is not J.MISSING:
        return None
    request_id = J.int64(J.get(root, 'id'))
    if request_id not in (1, 2):
        return None
    error = J.get(root, 'error')
    if J.obj(error) is not None:
        message = J.string(J.get(error, 'message'))
        if message is None:
            code = J.get(error, 'code')
            number = J.int64(code)
            text = str(number) if number is not None else J.string(code)
            message = 'JSON-RPC error ' + (text if text is not None else 'unknown')
        raise classify_failure(message)
    if request_id == 1:
        return INITIALIZE_OK
    result = J.get(root, 'result')
    if J.obj(result) is None:
        raise ProviderError(INVALID_RESPONSE)
    by_id = None
    pairs = J.obj(J.get(result, 'rateLimitsByLimitId'))
    if pairs is not None:
        # Swift builds a Dictionary(uniqueKeysWithValues:), which traps on a repeated key; keep the last.
        by_id = {}
        for key, value in pairs:
            snapshot = _snapshot(value)
            if snapshot is not None:
                by_id[key] = snapshot
    return parse_rate_limits_result(_snapshot(J.get(result, 'rateLimits')), by_id)


def parse_rate_limits_result(rate_limits, by_id):
    if by_id:
        entries = [(key, by_id[key]) for key in sorted(by_id, key=lambda k: (k != 'codex', canonical(k)))]
    elif rate_limits is not None:
        entries = [(rate_limits[0] if rate_limits[0] is not None else 'codex', rate_limits)]
    else:
        entries = []
    if not entries:
        raise ProviderError(INVALID_RESPONSE)
    groups = []
    for key, (_, limit_name, primary, secondary) in entries:
        if len(groups) >= MAX_GROUPS_PER_PROVIDER:
            break
        windows = []
        for dto, fallback in ((primary, ('hours', 5)), (secondary, ('days', 7))):
            if dto is None:
                continue
            used, mins, resets = dto
            remaining = (100 - (min(max(used, 0.0), 100.0) if math.isfinite(used) else 100.0)) / 100
            windows.append(QuotaWindow(period(mins, fallback), remaining, models.reset_state(resets, remaining)))
        if not windows:
            continue
        raw_name = trim(limit_name or '', WHITESPACES_AND_NEWLINES)
        groups.append(QuotaGroup('Codex' if key == 'codex' else (raw_name or key), windows))
    if not groups:
        raise ProviderError(INVALID_RESPONSE)
    return ProviderSnapshot(groups)


def period(minutes, fallback):
    if minutes is None or minutes <= 0:
        return fallback
    if 290 <= minutes <= 310:
        return ('hours', 5)
    if 1400 <= minutes <= 1480:
        return ('days', 1)
    if 10000 <= minutes <= 10200:
        return ('days', 7)
    if minutes % 1440 == 0:
        return ('days', minutes // 1440)
    if minutes % 60 == 0:
        return ('hours', minutes // 60)
    return ('minutes', minutes)
