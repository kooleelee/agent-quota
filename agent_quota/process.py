"""Port of the 2.x Swift Tests/reference/Core/ProcessRunner.swift: one poll loop for one-shot commands and line sessions."""
import errno
import fcntl
import os
import select
import signal
import subprocess
import sys
import threading
import time

from . import models
from .models import ProviderError, classify_failure

# Seconds on a clock that stops while the Mac sleeps, like Swift's uptime clock.
monotonic = time.monotonic

DEFAULT_MAX_STDOUT_BYTES = 1_048_576
DEFAULT_MAX_STDERR_BYTES = 16_384
NEUTRAL_WORKING_DIRECTORY = '/'
_F_SETNOSIGPIPE = 73

# Foundation starts each child in its own process group but keeps the controlling terminal.
# Python 3.11+ does the same; 3.9 and 3.10 can only start a new session (no terminal), which
# matters only to a CLI that prompts on the terminal.
SPAWN_GROUP = {'process_group': 0} if sys.version_info >= (3, 11) else {'start_new_session': True}

NONE, COMPLETED, TIMEOUT, CANCELLED, OUTPUT_LIMIT_EXCEEDED = 'none', 'completed', 'timeout', 'cancelled', 'outputLimit'
LAUNCH_FAILED = 'launchFailed'


class ProcessRunnerError(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def provider_error(error):
    """ProviderError.from(_:provider:)."""
    return ProviderError({TIMEOUT: models.TIMEOUT, CANCELLED: models.CANCELLED,
                          OUTPUT_LIMIT_EXCEEDED: models.OUTPUT_LIMIT_EXCEEDED}.get(error.reason, models.PROCESS_FAILED))


class ProcessResult:
    __slots__ = ('exit_code', 'stdout', 'stderr', 'stderr_truncated')

    def __init__(self, exit_code, stdout, stderr, stderr_truncated=False):
        self.exit_code, self.stdout, self.stderr, self.stderr_truncated = exit_code, stdout, stderr, stderr_truncated

    @property
    def safe_stderr_text(self):
        return safe_utf8_text(self.stderr, self.stderr_truncated)


class BoundedBuffer:
    def __init__(self, max_bytes):
        self._max = max_bytes
        self._data = bytearray()
        self._exceeded = False
        self._lock = threading.Lock()

    def append(self, chunk):
        """Appends up to the limit; True once the limit was exceeded."""
        if not chunk:
            return False
        with self._lock:
            remaining = self._max - len(self._data)
            if remaining <= 0:
                self._exceeded = True
                return True
            if len(chunk) > remaining:
                self._data += chunk[:remaining]
                self._exceeded = True
                return True
            self._data += chunk
            return False

    def snapshot(self):
        with self._lock:
            return bytes(self._data), self._exceeded

    def safe_utf8_text(self):
        return safe_utf8_text(*self.snapshot())


def safe_utf8_text(data, truncated):
    """Decodes captured bytes; when the cap cut the stream, drops the incomplete last word."""
    from .text import WHITESPACES_AND_NEWLINES, graphemes, trim
    if not data:
        return ''
    text = data.decode('utf-8', 'replace')
    if not truncated:
        return trim(text, WHITESPACES_AND_NEWLINES)
    clusters = graphemes(text)
    for index in range(len(clusters) - 1, -1, -1):
        if any(character in '\x20\x09\x0a\x0d\u2028\u2029' for character in clusters[index]):
            return trim(''.join(clusters[:index]), WHITESPACES_AND_NEWLINES)
    return ''


def _running(process):
    return process.poll() is None


def _wait_exit(process, seconds):
    """waitExitEvent: kqueue NOTE_EXIT for at most `seconds`."""
    if seconds <= 0 or process.pid <= 0 or not _running(process):
        return
    try:
        kq = select.kqueue()
    except OSError:
        time.sleep(min(seconds, 0.05))
        return
    try:
        event = select.kevent(process.pid, filter=select.KQ_FILTER_PROC,
                              flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT, fflags=select.KQ_NOTE_EXIT)
        kq.control([event], 1, seconds)
    except OSError:
        pass
    finally:
        kq.close()


class TerminationGuard:
    """Lifecycle of one child: a stop reason, SIGTERM then SIGKILL 0.35 s later, and reaping."""

    def __init__(self, process):
        self._process = process
        self._lock = threading.Lock()
        self._started = False
        self._reason = NONE
        self._signaled = False
        self._reaped = False
        self._token = 0

    @property
    def stop_reason(self):
        with self._lock:
            return self._reason

    def _kill(self, sig):
        try:
            self._process.send_signal(sig)
        except OSError:
            pass

    def _trigger(self, mutate):
        with self._lock:
            mutate()
            if not (self._started and not self._signaled and not self._reaped
                    and self._reason not in (NONE, COMPLETED)):
                return
            self._signaled = True
            self._kill(signal.SIGTERM)
            self._token += 1
            token = self._token
        timer = threading.Timer(0.35, self._scheduled_kill, args=(token,))
        timer.daemon = True
        timer.start()

    def _scheduled_kill(self, token):
        with self._lock:
            if self._started and not self._reaped and self._token == token:
                self._kill(signal.SIGKILL)

    def mark_started(self):
        def mutate():
            self._started = True
        self._trigger(mutate)

    def abort(self, reason):
        def mutate():
            if self._reason == NONE:
                self._reason = reason
        self._trigger(mutate)

    def mark_logical_completion(self):
        with self._lock:
            if self._reason != NONE:
                return False
            self._reason = COMPLETED
            return True

    def mark_reaped(self):
        with self._lock:
            self._reaped = True
            self._token += 1

    def ensure_reaped(self, grace_seconds=0.0):
        with self._lock:
            started, reaped, signaled = self._started, self._reaped, self._signaled
        if not started or reaped:
            return
        if grace_seconds > 0 and not signaled and _running(self._process):
            _wait_exit(self._process, grace_seconds)
        if _running(self._process):
            with self._lock:
                if not self._reaped and not self._signaled:
                    self._signaled = True
                    self._kill(signal.SIGTERM)
            if _running(self._process):
                _wait_exit(self._process, 0.35)
            with self._lock:
                if not self._reaped and _running(self._process):
                    self._kill(signal.SIGKILL)
        self._process.wait()
        self.mark_reaped()


def _check(reason):
    if reason in (TIMEOUT, CANCELLED, OUTPUT_LIMIT_EXCEEDED):
        raise ProcessRunnerError(reason)


def _close(fd):
    try:
        os.close(fd)
    except OSError:
        pass


def _launch_path(path):
    """Foundation's Process launches `path.standardizingPath`, which drops a leading /private
    when the shorter path still exists (/private/var/x runs as /var/x)."""
    if path.startswith('/private/') and os.path.lexists(path[8:]):
        return path[8:]
    return path


def _run_core(executable, arguments, env, cwd, timeout, max_stderr, interactive, grace, initial_write,
              on_stdout, on_finish):
    executable = _launch_path(executable)
    try:
        child = subprocess.Popen([executable, *arguments], executable=executable,
                                 stdin=subprocess.PIPE if interactive else subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, cwd=cwd,
                                 close_fds=True, bufsize=0, **SPAWN_GROUP)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise ProcessRunnerError(LAUNCH_FAILED) from None
    guard = TerminationGuard(child)
    guard.mark_started()
    in_fd = child.stdin.fileno() if interactive else -1
    if in_fd >= 0:
        try:
            fcntl.fcntl(in_fd, _F_SETNOSIGPIPE, 1)
        except OSError:
            pass
    out_fd, err_fd = child.stdout.fileno(), child.stderr.fileno()
    fds = {'out': out_fd, 'err': err_fd}
    err_buf = BoundedBuffer(max_stderr)
    deadline = monotonic() + timeout
    timer = threading.Timer(timeout, guard.abort, args=(TIMEOUT,))
    timer.daemon = True
    timer.start()

    def drain_err():
        if fds['err'] < 0 or err_buf.snapshot()[1]:
            return
        end = min(deadline, monotonic() + 0.2)
        while fds['err'] >= 0 and monotonic() < end and guard.stop_reason in (NONE, COMPLETED):
            poller = select.poll()
            poller.register(fds['err'], select.POLLIN)
            try:
                events = poller.poll(int(max(1, min((end - monotonic()) * 1000, 50))))
            except InterruptedError:
                continue
            except OSError:
                break
            if not events:
                continue
            chunk = b''
            if events[0][1] & (select.POLLIN | select.POLLHUP):
                try:
                    chunk = os.read(fds['err'], 4096)
                except InterruptedError:
                    continue
                except OSError:
                    chunk = b''
            if chunk:
                if err_buf.append(chunk):
                    break
            else:
                fds['err'] = -1
                break

    def write_frame(data):
        view = memoryview(data)
        try:
            while view:
                view = view[os.write(in_fd, view):]
        except OSError:
            child.stdin.close()
            drain_err()
            raise

    try:
        if initial_write is not None:
            write_frame(initial_write)
        size, post_exit = (4096 if interactive else 16_384), None
        while fds['out'] >= 0 or (not interactive and fds['err'] >= 0):
            if guard.stop_reason in (TIMEOUT, CANCELLED, OUTPUT_LIMIT_EXCEEDED):
                break
            now = monotonic()
            if now >= deadline:
                guard.abort(TIMEOUT)
                break
            if not interactive and not _running(child):
                post_exit = post_exit if post_exit is not None else min(deadline, now + 0.5)
                if now >= post_exit:
                    break
            poller = select.poll()
            if fds['out'] >= 0:
                poller.register(fds['out'], select.POLLIN)
            if fds['err'] >= 0:
                poller.register(fds['err'], select.POLLIN)
            limit = min(deadline, post_exit if post_exit is not None else deadline)
            try:
                events = dict(poller.poll(int(min(max((limit - now) * 1000, 1), 500 if interactive else 250))))
            except InterruptedError:
                continue
            except OSError:
                break
            if not events:
                continue
            if fds['err'] >= 0 and events.get(fds['err']):
                try:
                    chunk = os.read(fds['err'], size)
                except InterruptedError:
                    chunk = None
                except OSError:
                    chunk = b''
                if chunk:
                    if err_buf.append(chunk) and not interactive and not _running(child):
                        fds['err'] = -1
                elif chunk is not None:
                    fds['err'] = -1
            if fds['out'] >= 0 and events.get(fds['out']):
                try:
                    chunk = os.read(fds['out'], size)
                except InterruptedError:
                    chunk = None
                except OSError:
                    chunk = b''
                if chunk:
                    done = on_stdout(chunk, write_frame)
                    if done is not None:
                        guard.mark_logical_completion()
                        return done
                elif chunk is not None:
                    fds['out'] = -1
        return on_finish(child, guard, err_buf, fds['out'] < 0, fds['err'] < 0, write_frame, drain_err)
    finally:
        timer.cancel()
        if interactive:
            try:
                child.stdin.close()
            except OSError:
                pass
        guard.ensure_reaped(grace)
        for stream in (child.stdout, child.stderr):
            try:
                stream.close()
            except OSError:
                pass


def run_one_shot(executable, arguments, env, timeout, max_stdout=DEFAULT_MAX_STDOUT_BYTES,
                 max_stderr=DEFAULT_MAX_STDERR_BYTES, cwd=None):
    """Raises ProcessRunnerError; otherwise returns the exit status and the captured output."""
    out_buf = BoundedBuffer(max_stdout)
    deadline = monotonic() + timeout

    def on_stdout(chunk, _write):
        if out_buf.append(chunk):
            raise ProcessRunnerError(OUTPUT_LIMIT_EXCEEDED)
        return None

    def on_finish(child, guard, err_buf, out_eof, err_eof, _write, _drain):
        # A child may close stdout and stderr and keep running: the timeout still applies until it exits.
        # (Swift 2.7.0 marked completion at end of output, which disarmed the timeout and waited forever.)
        while out_eof and err_eof and _running(child):
            remaining = deadline - monotonic()
            if remaining <= 0:
                guard.abort(TIMEOUT)
                break
            _wait_exit(child, remaining)
            if _running(child):
                time.sleep(0.005)  # NOTE_EXIT can arrive just before the child can be reaped
        if out_eof and err_eof and not _running(child) and guard.mark_logical_completion():
            child.wait()
            guard.mark_reaped()
        else:
            guard.ensure_reaped()
        _check(guard.stop_reason)
        out, exceeded = out_buf.snapshot()
        if exceeded:
            raise ProcessRunnerError(OUTPUT_LIMIT_EXCEEDED)
        err, truncated = err_buf.snapshot()
        return ProcessResult(child.returncode, out, err, truncated)

    return _run_core(executable, arguments, env, cwd, timeout, max_stderr, False, 0.0, None, on_stdout, on_finish)


def run_line_session(executable, arguments, env, timeout, max_line_bytes, max_total_stdout_bytes, max_lines,
                     initial_write, on_line):
    """An interactive child on stdin/stdout lines; `on_line(line, at_eof, write)` returns a result
    to finish. Raises ProviderError."""
    state = {'line': bytearray(), 'total': 0, 'lines': 0}

    def dispatch(raw, eof, write):
        if raw.endswith(b'\r'):
            raw = raw[:-1]
        if not raw:
            return None
        state['lines'] += 1
        if state['lines'] > max_lines:
            raise ProcessRunnerError(OUTPUT_LIMIT_EXCEEDED)
        return on_line(bytes(raw), eof, write)

    def on_stdout(chunk, write):
        state['total'] += len(chunk)
        if state['total'] > max_total_stdout_bytes:
            raise ProcessRunnerError(OUTPUT_LIMIT_EXCEEDED)
        line = state['line']
        line += chunk
        start = 0
        while True:
            nl = line.find(b'\n', start)
            if nl < 0:
                break
            if nl - start > max_line_bytes:
                raise ProcessRunnerError(OUTPUT_LIMIT_EXCEEDED)
            item = line[start:nl]
            start = nl + 1
            value = dispatch(item, False, write)
            if value is not None:
                return value
        if start:
            del line[:start]
        if len(line) > max_line_bytes:
            raise ProcessRunnerError(OUTPUT_LIMIT_EXCEEDED)
        return None

    def on_finish(_child, guard, err_buf, _out_eof, _err_eof, write, drain):
        if state['line']:
            value = dispatch(state['line'], True, write)
            if value is not None:
                guard.mark_logical_completion()
                return value
        _check(guard.stop_reason)
        drain()
        guard.ensure_reaped(0.15)
        _check(guard.stop_reason)
        raise classify_failure(err_buf.safe_utf8_text())

    try:
        return _run_core(executable, arguments, env, NEUTRAL_WORKING_DIRECTORY, timeout, DEFAULT_MAX_STDERR_BYTES,
                         True, 0.15, initial_write, on_stdout, on_finish)
    except ProviderError:
        raise
    except ProcessRunnerError as error:
        raise provider_error(error) from None
    except OSError:
        # A failed write to the child's stdin: Foundation's error text classifies as processFailed.
        raise ProviderError(models.PROCESS_FAILED) from None
