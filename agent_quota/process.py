"""Subprocess runner for one-shot commands and line sessions with lock-safe reaping."""
import fcntl, os, select, _signal, subprocess, sys, threading, time
from . import models
from .models import ProviderError, classify_failure

monotonic = time.monotonic
DEFAULT_MAX_STDOUT_BYTES, DEFAULT_MAX_STDERR_BYTES, NEUTRAL_WORKING_DIRECTORY = 1_048_576, 16_384, '/'
SPAWN_GROUP = {'process_group': 0} if sys.version_info >= (3, 11) else {'start_new_session': True}
NONE, COMPLETED, TIMEOUT, CANCELLED, OUTPUT_LIMIT_EXCEEDED, LAUNCH_FAILED = 'none', 'completed', 'timeout', 'cancelled', 'outputLimit', 'launchFailed'
_ERR_MAP = {TIMEOUT: models.TIMEOUT, CANCELLED: models.CANCELLED, OUTPUT_LIMIT_EXCEEDED: models.OUTPUT_LIMIT_EXCEEDED}


class ProcessRunnerError(Exception):
    def __init__(self, reason): super().__init__(reason); self.reason = reason
def provider_error(error): return ProviderError(_ERR_MAP.get(error.reason, models.PROCESS_FAILED))
class ProcessResult:
    __slots__ = ('exit_code', 'stdout', 'stderr', 'stderr_truncated')
    def __init__(self, exit_code, stdout, stderr, stderr_truncated=False):
        self.exit_code, self.stdout, self.stderr, self.stderr_truncated = exit_code, stdout, stderr, stderr_truncated
    @property
    def safe_stderr_text(self): return safe_utf8_text(self.stderr, self.stderr_truncated)
class BoundedBuffer:
    def __init__(self, max_bytes): self._max, self._data, self._exceeded, self._lock = max_bytes, bytearray(), False, threading.Lock()
    def append(self, chunk):
        if not chunk: return False
        with self._lock:
            if (rem := self._max - len(self._data)) <= 0: self._exceeded = True; return True
            if len(chunk) > rem: self._data += chunk[:rem]; self._exceeded = True; return True
            self._data += chunk; return False
    def snapshot(self):
        with self._lock: return bytes(self._data), self._exceeded
    def safe_utf8_text(self): return safe_utf8_text(*self.snapshot())


def safe_utf8_text(data, truncated):
    from .text import WHITESPACES_AND_NEWLINES, graphemes, trim
    if not data: return ''
    text = data.decode('utf-8', 'replace')
    if not truncated: return trim(text, WHITESPACES_AND_NEWLINES)
    clusters = graphemes(text)
    for i in range(len(clusters) - 1, -1, -1):
        if any(c in ' \t\n\r\u2028\u2029' for c in clusters[i]): return trim(''.join(clusters[:i]), WHITESPACES_AND_NEWLINES)
    return ''


def _wait_exit(process, seconds):
    if seconds <= 0 or process.pid <= 0 or process.returncode is not None: return
    try: kq = select.kqueue()
    except OSError: time.sleep(min(seconds, 0.05)); return
    try: kq.control([select.kevent(process.pid, filter=select.KQ_FILTER_PROC, flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT, fflags=select.KQ_NOTE_EXIT)], 1, seconds)
    except OSError: pass
    finally: kq.close()


def _close(*streams):
    for s in streams:
        if s is not None:
            try: s.close()
            except OSError: pass


class TerminationGuard:
    """Lock-protected child lifecycle: monotonic stop reason, single SIGTERM, zero PID-reuse kill."""
    def __init__(self, process):
        self._p, self._lock, self._reason, self._token, self._timer = process, threading.Lock(), NONE, 0, None
        self._signaled = self._reaped = False

    @property
    def stop_reason(self):
        with self._lock: return self._reason
    def _finish_locked(self):
        self._reaped = True; self._token += 1
        if self._timer is not None: self._timer.cancel(); self._timer = None
    def _running_locked(self):
        if self._reaped: return False
        if self._p.poll() is not None: self._finish_locked(); return False
        return True
    def is_running(self):
        with self._lock: return self._running_locked()
    def _kill_locked(self, sig):
        if not self._reaped and self._p.poll() is None:
            try: self._p.send_signal(sig)
            except OSError: pass
        elif self._p.returncode is not None: self._finish_locked()
    def _scheduled_kill(self, token):
        with self._lock:
            if not self._reaped and self._token == token: self._kill_locked(_signal.SIGKILL)
    def abort(self, reason):
        with self._lock:
            if self._reason == NONE: self._reason = reason
            if self._signaled or self._reaped or self._reason in (NONE, COMPLETED): return
            self._signaled = True; self._kill_locked(_signal.SIGTERM)
            if self._reaped: return
            self._token += 1; self._timer = threading.Timer(0.35, self._scheduled_kill, args=(self._token,))
            self._timer.daemon = True; self._timer.start()
    def mark_logical_completion(self):
        with self._lock:
            if self._reason != NONE: return False
            self._reason = COMPLETED; return True
    def ensure_reaped(self, grace_seconds=0.0):
        with self._lock:
            if not self._running_locked(): return
            signaled = self._signaled
        if grace_seconds > 0 and not signaled: _wait_exit(self._p, grace_seconds)
        with self._lock:
            if not self._running_locked(): return
            if not self._signaled: self._signaled = True; self._kill_locked(_signal.SIGTERM)
        _wait_exit(self._p, 0.35)
        with self._lock:
            if self._running_locked(): self._kill_locked(_signal.SIGKILL)
            self._token += 1
            if self._timer is not None: self._timer.cancel(); self._timer = None
        self._p.wait()
        with self._lock: self._finish_locked()


def _read_fd(fd, size):
    try: return os.read(fd, size)
    except InterruptedError: return None
    except OSError: return b''


def _run_core(executable, arguments, env, cwd, timeout, max_stderr, interactive, grace, initial_write, on_stdout, on_finish):
    if executable.startswith('/private/') and os.path.lexists(executable[8:]): executable = executable[8:]
    try:
        child = subprocess.Popen([executable, *arguments], executable=executable, stdin=subprocess.PIPE if interactive else subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, cwd=cwd, close_fds=True, bufsize=0, **SPAWN_GROUP)
    except (OSError, ValueError, subprocess.SubprocessError): raise ProcessRunnerError(LAUNCH_FAILED) from None
    guard, in_fd = TerminationGuard(child), child.stdin.fileno() if interactive else -1
    if in_fd >= 0:
        try: fcntl.fcntl(in_fd, 73, 1)
        except OSError: pass
    out_fd, err_fd = child.stdout.fileno(), child.stderr.fileno()
    poller = select.poll(); poller.register(out_fd, select.POLLIN); poller.register(err_fd, select.POLLIN)
    err_buf, deadline = BoundedBuffer(max_stderr), monotonic() + timeout
    timer = threading.Timer(timeout, guard.abort, args=(TIMEOUT,)); timer.daemon = True; timer.start()

    def drop(fd):
        try: poller.unregister(fd)
        except (KeyError, OSError): pass

    def drain_err():
        nonlocal err_fd
        if err_fd < 0: return
        end, ep = min(deadline, monotonic() + 0.2), select.poll(); ep.register(err_fd, select.POLLIN)
        while err_fd >= 0 and not err_buf.snapshot()[1] and monotonic() < end and guard.stop_reason in (NONE, COMPLETED):
            try: ready = ep.poll(int(max(1, min((end - monotonic()) * 1000, 50))))
            except InterruptedError: continue
            except OSError: break
            if not ready: continue
            if (chunk := _read_fd(err_fd, 4096)):
                if err_buf.append(chunk): break
            elif chunk is not None: drop(err_fd); err_fd = -1; break

    def write_frame(data):
        view = memoryview(data)
        try:
            while view: view = view[os.write(in_fd, view):]
        except OSError: _close(child.stdin); drain_err(); raise classify_failure(err_buf.safe_utf8_text()) from None

    try:
        if initial_write is not None: write_frame(initial_write)
        size, post_exit = (4096 if interactive else 16_384), None
        while out_fd >= 0 or (not interactive and err_fd >= 0):
            if guard.stop_reason in _ERR_MAP: break
            if (now := monotonic()) >= deadline: guard.abort(TIMEOUT); break
            if not interactive and not guard.is_running() and now >= (post_exit := min(deadline, now + 0.5) if post_exit is None else post_exit): break
            try: evs = dict(poller.poll(int(min(max((min(deadline, post_exit or deadline) - now) * 1000, 1), 500 if interactive else 250))))
            except InterruptedError: continue
            except OSError: break
            if err_fd >= 0 and evs.get(err_fd):
                if (chunk := _read_fd(err_fd, size)):
                    if err_buf.append(chunk) and not interactive and not guard.is_running(): drop(err_fd); err_fd = -1
                elif chunk is not None: drop(err_fd); err_fd = -1
            if out_fd >= 0 and evs.get(out_fd):
                if (chunk := _read_fd(out_fd, size)):
                    if (done := on_stdout(chunk, write_frame)) is not None: guard.mark_logical_completion(); return done
                elif chunk is not None: drop(out_fd); out_fd = -1
        return on_finish(child, guard, err_buf, out_fd < 0, err_fd < 0, write_frame, drain_err)
    except ProcessRunnerError as err: guard.abort(err.reason); raise
    finally: timer.cancel(); _close(child.stdin if interactive else None); guard.ensure_reaped(grace); _close(child.stdout, child.stderr)


def run_one_shot(executable, arguments, env, timeout, max_stdout=DEFAULT_MAX_STDOUT_BYTES, max_stderr=DEFAULT_MAX_STDERR_BYTES, cwd=None):
    out_buf, deadline = BoundedBuffer(max_stdout), monotonic() + timeout

    def on_stdout(chunk, _):
        if out_buf.append(chunk): raise ProcessRunnerError(OUTPUT_LIMIT_EXCEEDED)

    def on_finish(child, guard, err_buf, out_eof, err_eof, *_):
        while out_eof and err_eof and guard.is_running():
            if (rem := deadline - monotonic()) <= 0: guard.abort(TIMEOUT); break
            _wait_exit(child, rem)
            if guard.is_running(): time.sleep(0.005)
        if not (out_eof and err_eof and not guard.is_running() and guard.mark_logical_completion()): guard.ensure_reaped()
        if (r := guard.stop_reason) in _ERR_MAP: raise ProcessRunnerError(r)
        out, exceeded = out_buf.snapshot()
        if exceeded: raise ProcessRunnerError(OUTPUT_LIMIT_EXCEEDED)
        return ProcessResult(child.returncode, out, *err_buf.snapshot())

    return _run_core(executable, arguments, env, cwd, timeout, max_stderr, False, 0.0, None, on_stdout, on_finish)


def run_line_session(executable, arguments, env, timeout, max_line_bytes, max_total_stdout_bytes, max_lines, initial_write, on_line):
    line_buf, total, lines = bytearray(), 0, 0

    def dispatch(raw, eof, write):
        nonlocal lines
        if not (raw := raw[:-1] if raw.endswith(b'\r') else raw): return None
        if (lines := lines + 1) > max_lines: raise ProcessRunnerError(OUTPUT_LIMIT_EXCEEDED)
        return on_line(bytes(raw), eof, write)

    def on_stdout(chunk, write):
        nonlocal total
        if (total := total + len(chunk)) > max_total_stdout_bytes: raise ProcessRunnerError(OUTPUT_LIMIT_EXCEEDED)
        line_buf.extend(chunk); start = 0
        while (nl := line_buf.find(b'\n', start)) >= 0:
            if nl - start > max_line_bytes: raise ProcessRunnerError(OUTPUT_LIMIT_EXCEEDED)
            val = dispatch(line_buf[start:nl], False, write); start = nl + 1
            if val is not None: return val
        if start: del line_buf[:start]
        if len(line_buf) > max_line_bytes: raise ProcessRunnerError(OUTPUT_LIMIT_EXCEEDED)

    def on_finish(_child, guard, err_buf, _out_eof, _err_eof, write, drain):
        if line_buf and (val := dispatch(line_buf, True, write)) is not None: guard.mark_logical_completion(); return val
        if (r := guard.stop_reason) in _ERR_MAP: raise ProcessRunnerError(r)
        drain(); guard.ensure_reaped(0.15)
        if (r := guard.stop_reason) in _ERR_MAP: raise ProcessRunnerError(r)
        raise classify_failure(err_buf.safe_utf8_text())

    try: return _run_core(executable, arguments, env, NEUTRAL_WORKING_DIRECTORY, timeout, DEFAULT_MAX_STDERR_BYTES, True, 0.15, initial_write, on_stdout, on_finish)
    except ProviderError: raise
    except ProcessRunnerError as err: raise provider_error(err) from None
    except OSError: raise ProviderError(models.PROCESS_FAILED) from None
