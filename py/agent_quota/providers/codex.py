"""Port of Sources/Core/CodexProvider.swift: one `codex app-server --stdio` JSON-RPC session."""
import os
import select

from .. import environment, fjson, models, process
from ..constants import CODEX_SECONDS, VERSION
from ..models import (CODEX, INVALID_RESPONSE, OUTPUT_LIMIT_EXCEEDED, PROCESS_FAILED, ProviderError,
                      ProviderSnapshot, QuotaGroup, QuotaWindow, classify_failure)
from ..text import WHITESPACES_AND_NEWLINES, canonical, trim

MAX_LINE_BYTES = 262_144  # 256 KB per JSON-RPC line
MAX_TOTAL_STDOUT_BYTES = 1_048_576  # 1 MB total stdout
MAX_LINES = 500

INITIALIZE_OK = 'initializeOK'


def _request(text):
    # Swift's JSONEncoder escapes "/" and orders keys at random; codex reads any order.
    return (text.replace('/', '\\/') + '\n').encode('utf-8')


class CodexProvider:
    provider = CODEX

    def __init__(self, client_version=VERSION, timeout_seconds=CODEX_SECONDS):
        self.client_version = client_version
        self.timeout_seconds = timeout_seconds

    def fetch(self):
        resolved = environment.resolve_provider_executable(CODEX.cli_name)
        if resolved is None:
            raise ProviderError(models.CLI_NOT_FOUND)
        env = environment.provider_environment(CODEX, resolved.extra_safe_path_dirs)
        try:
            child = process.spawn(resolved.executable_path, ['app-server', '--stdio'], env,
                                  process.NEUTRAL_WORKING_DIRECTORY)
        except (OSError, ValueError):
            raise ProviderError(PROCESS_FAILED) from None
        return _Session(child, self).run()


class _Session:
    def __init__(self, child, provider):
        self.child = child
        self.provider = provider
        self.guard = process.TerminationGuard(child)
        self.guard.mark_started()
        self.stderr_buffer = process.BoundedBuffer(process.DEFAULT_MAX_STDERR_BYTES)
        self.stdin_fd = child.stdin.fileno()
        self.stdout_fd = child.stdout.fileno()
        self.stderr_fd = child.stderr.fileno()
        self.deadline = 0.0

    def run(self):
        timer = None
        try:
            self.deadline = process.monotonic() + self.provider.timeout_seconds
            timer = process.arm_timeout(self.provider.timeout_seconds, self.guard)
            return self._converse()
        finally:
            if timer is not None:
                timer.cancel()
            self._close(self.child.stdin)
            self.guard.ensure_reaped(0.15)
            self._close(self.child.stdout)
            self._close(self.child.stderr)

    @staticmethod
    def _close(stream):
        try:
            stream.close()
        except OSError:
            pass

    def _throw_if_aborted(self):
        reason = self.guard.stop_reason
        if reason in (process.TIMEOUT, process.CANCELLED, process.OUTPUT_LIMIT_EXCEEDED):
            raise ProviderError({process.TIMEOUT: models.TIMEOUT, process.CANCELLED: models.CANCELLED,
                                 process.OUTPUT_LIMIT_EXCEEDED: OUTPUT_LIMIT_EXCEEDED}[reason])

    def _abort(self, reason, kind):
        self.guard.abort(reason)
        raise ProviderError(kind)

    def _drain_stderr_bounded(self, max_seconds=0.2):
        if self.stderr_fd < 0 or self.stderr_buffer.exceeded:
            return
        drain_deadline = min(self.deadline, process.monotonic() + max_seconds)
        while self.stderr_fd >= 0:
            if process.monotonic() >= drain_deadline:
                break
            if self.guard.stop_reason not in (process.NONE, process.COMPLETED):
                break
            wait_ms = int(max(1, min((drain_deadline - process.monotonic()) * 1000.0, 50)))
            poller = select.poll()
            poller.register(self.stderr_fd, select.POLLIN)
            try:
                events = poller.poll(wait_ms)
            except OSError:
                break
            if not events:
                continue
            if events[0][1] & (select.POLLIN | select.POLLHUP):
                try:
                    chunk = os.read(self.stderr_fd, 4096)
                except OSError:
                    chunk = b''
                if chunk:
                    if self.stderr_buffer.append(chunk):
                        break
                else:
                    self.stderr_fd = -1
                    break
            else:
                self.stderr_fd = -1
                break

    def _write_line(self, payload):
        try:
            view = memoryview(payload)
            while view:
                written = os.write(self.stdin_fd, view)
                view = view[written:]
        except OSError as error:
            self._close(self.child.stdin)
            # Surface timeout/cancel/limit aborts before classifying EPIPE as a failure.
            self._throw_if_aborted()
            self._drain_stderr_bounded()
            self.guard.ensure_reaped(0.15)
            self._throw_if_aborted()
            text = self.stderr_buffer.safe_utf8_text()
            raise classify_failure(text if text else str(error)) from None

    def _converse(self):
        version = self.provider.client_version
        self._write_line(_request('{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"clientInfo":'
                                  '{"name":"agent-quota","version":"%s"},"capabilities":{}}}' % version))
        line_buffer = bytearray()
        total_read = 0
        lines_processed = 0
        sent_rate_limits_request = False

        def process_line(line):
            nonlocal lines_processed, sent_rate_limits_request
            if not line:
                return None
            lines_processed += 1
            if lines_processed > MAX_LINES:
                self._abort(process.OUTPUT_LIMIT_EXCEEDED, OUTPUT_LIMIT_EXCEEDED)
            outcome = parse_jsonrpc_line(bytes(line))
            if outcome is None:
                return None
            if outcome == INITIALIZE_OK:
                if not sent_rate_limits_request:
                    sent_rate_limits_request = True
                    self._write_line(_request('{"jsonrpc":"2.0","method":"initialized","params":{}}'))
                    self._write_line(_request('{"jsonrpc":"2.0","id":2,"method":"account/rateLimits/read",'
                                              '"params":null}'))
                return None
            self.guard.mark_logical_completion()
            return outcome

        while True:
            self._throw_if_aborted()
            remaining_ms = int(min(max((self.deadline - process.monotonic()) * 1000.0, 0.0), 500.0))
            if remaining_ms <= 0:
                self._abort(process.TIMEOUT, models.TIMEOUT)
            poller = select.poll()
            poller.register(self.stdout_fd, select.POLLIN)
            if self.stderr_fd >= 0:
                poller.register(self.stderr_fd, select.POLLIN)
            try:
                events = dict(poller.poll(remaining_ms))
            except OSError:
                break
            if not events:
                continue
            # Drain stderr first when readable; stop polling it at EOF so poll never spins.
            if self.stderr_fd >= 0 and events.get(self.stderr_fd):
                try:
                    chunk = os.read(self.stderr_fd, 4096)
                except OSError:
                    chunk = b''
                if chunk:
                    self.stderr_buffer.append(chunk)
                else:
                    self.stderr_fd = -1
            if events.get(self.stdout_fd):
                try:
                    chunk = os.read(self.stdout_fd, 4096)
                except InterruptedError:
                    continue
                except OSError:
                    break
                if not chunk:
                    break
                total_read += len(chunk)
                if total_read > MAX_TOTAL_STDOUT_BYTES:
                    self._abort(process.OUTPUT_LIMIT_EXCEEDED, OUTPUT_LIMIT_EXCEEDED)
                line_buffer += chunk
                start = 0
                while True:
                    newline = line_buffer.find(b'\n', start)
                    if newline < 0:
                        break
                    if newline - start > MAX_LINE_BYTES:
                        self._abort(process.OUTPUT_LIMIT_EXCEEDED, OUTPUT_LIMIT_EXCEEDED)
                    line = line_buffer[start:newline]
                    start = newline + 1
                    snapshot = process_line(line)
                    if snapshot is not None:
                        return snapshot
                if start:
                    del line_buffer[:start]
                if len(line_buffer) > MAX_LINE_BYTES:
                    self._abort(process.OUTPUT_LIMIT_EXCEEDED, OUTPUT_LIMIT_EXCEEDED)

        if line_buffer:
            snapshot = process_line(line_buffer)
            if snapshot is not None:
                return snapshot
        self._throw_if_aborted()
        self._drain_stderr_bounded()
        self.guard.ensure_reaped(0.15)
        # Re-check after the grace window so a timeout arriving during exit isn't misclassified.
        self._throw_if_aborted()
        raise classify_failure(self.stderr_buffer.safe_utf8_text())


# Pure JSON-RPC parsing, typed like the Swift Codable structs.

def _error(value):
    error = fjson.as_object(value)
    message = fjson.optional(error, 'message', fjson.as_string)
    found, code = error.lookup('code')
    description = 'unknown'
    if found and code is not None:
        try:
            description = str(fjson.as_int(code))
        except fjson.JSONError:
            try:
                description = fjson.as_string(code)
            except fjson.JSONError:
                pass
    return message, description


def _window(value):
    window = fjson.as_object(value)
    return (fjson.required(window, 'usedPercent', fjson.as_double),
            fjson.optional(window, 'windowDurationMins', fjson.as_int),
            fjson.optional(window, 'resetsAt', fjson.as_double))


def _snapshot(value):
    snapshot = fjson.as_object(value)
    return {'limitId': fjson.optional(snapshot, 'limitId', fjson.as_string),
            'limitName': fjson.optional(snapshot, 'limitName', fjson.as_string),
            'primary': fjson.optional(snapshot, 'primary', _window),
            'secondary': fjson.optional(snapshot, 'secondary', _window)}


def _result(value):
    result = fjson.as_object(value)
    return (fjson.optional(result, 'rateLimits', _snapshot),
            fjson.optional(result, 'rateLimitsByLimitId',
                           lambda v: [(key, _snapshot(item)) for key, item in fjson.as_object(v).items()]))


def parse_jsonrpc_line(data):
    """None for lines to ignore, INITIALIZE_OK, or a ProviderSnapshot; raises ProviderError."""
    try:
        envelope = fjson.as_object(fjson.loads(data))
        request_id = fjson.optional(envelope, 'id', fjson.as_int)
        method = fjson.optional(envelope, 'method', fjson.as_string)
        error = fjson.optional(envelope, 'error', _error)
    except fjson.JSONError:
        return None
    if method is not None or request_id is None or request_id not in (1, 2):
        return None
    if error is not None:
        message, code = error
        raise classify_failure(message if message is not None else f'JSON-RPC error {code}')
    if request_id == 1:
        return INITIALIZE_OK
    try:
        result = fjson.optional(envelope, 'result', _result)
    except fjson.JSONError:
        raise ProviderError(INVALID_RESPONSE) from None
    if result is None:
        raise ProviderError(INVALID_RESPONSE)
    return parse_rate_limits_result(*result)


def parse_rate_limits_result(rate_limits, by_limit_id):
    entries = []
    if by_limit_id:
        entries = sorted(by_limit_id, key=lambda item: (item[0] != 'codex', canonical(item[0])))
    elif rate_limits is not None:
        entries = [(rate_limits['limitId'] if rate_limits['limitId'] is not None else 'codex', rate_limits)]
    if not entries:
        raise ProviderError(INVALID_RESPONSE)
    groups = []
    # Cap groups with windows: an empty entry never displaces a real one.
    for key, snapshot in entries:
        if len(groups) >= models.MAX_GROUPS_PER_PROVIDER:
            break
        windows = []
        if snapshot['primary'] is not None:
            windows.append(_build_window(snapshot['primary'], ('hours', 5)))
        if snapshot['secondary'] is not None:
            windows.append(_build_window(snapshot['secondary'], ('days', 7)))
        if not windows:
            continue
        name = trim(snapshot['limitName'], WHITESPACES_AND_NEWLINES) if snapshot['limitName'] is not None else ''
        title = 'Codex' if key == 'codex' else (name or key)
        groups.append(QuotaGroup(title, windows))
    if not groups:
        raise ProviderError(INVALID_RESPONSE)
    return ProviderSnapshot(groups)


def _build_window(window, fallback):
    used_percent, minutes, resets_at = window
    used = min(max(used_percent, 0.0), 100.0)
    remaining = (100 - used) / 100
    return QuotaWindow(period(minutes, fallback), remaining, models.reset_state(resets_at, remaining))


def period(minutes, fallback):
    """Codex sometimes reports approximate standard windows. Preserve unusual durations exactly."""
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
