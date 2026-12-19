"""Port of the parts of Sources/Core/ProcessRunner.swift the Codex session uses.

Not ported yet: `runOneShot` (Claude Code and Antigravity need it).
"""
import os
import signal
import subprocess
import sys
import threading
import time

# Seconds on a clock that stops while the Mac sleeps, like Swift's uptime clock.
monotonic = time.monotonic

DEFAULT_MAX_STDOUT_BYTES = 1_048_576
DEFAULT_MAX_STDERR_BYTES = 16_384
# Keep Codex and Antigravity out of the caller's project.
NEUTRAL_WORKING_DIRECTORY = '/'

# Foundation starts each child in its own process group but keeps the controlling terminal.
# Python 3.11+ does the same; 3.9 and 3.10 can only start a new session (no terminal), which
# matters only to a CLI that prompts on the terminal.
SPAWN_GROUP = {'process_group': 0} if sys.version_info >= (3, 11) else {'start_new_session': True}

NONE = 'none'
COMPLETED = 'completed'
TIMEOUT = 'timeout'
CANCELLED = 'cancelled'
OUTPUT_LIMIT_EXCEEDED = 'outputLimitExceeded'


class BoundedBuffer:
    """Thread-safe bounded byte accumulator."""

    def __init__(self, max_bytes):
        self._max = max_bytes
        self._data = bytearray()
        self._exceeded = False
        self._lock = threading.Lock()

    def append(self, chunk):
        """Appends up to the limit. Returns True if the limit was exceeded."""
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

    @property
    def exceeded(self):
        with self._lock:
            return self._exceeded

    def safe_utf8_text(self):
        with self._lock:
            data, exceeded = bytes(self._data), self._exceeded
        return safe_utf8_text(data, exceeded)


def safe_utf8_text(data, truncated):
    """Decodes captured bytes; if the cap cut the stream, drops the incomplete trailing token."""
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


class TerminationGuard:
    """Lifecycle of one child. Separates logical completion from OS termination, so interactive
    servers (like `codex app-server`) are still terminated and reaped."""

    def __init__(self, process):
        self._process = process
        self._lock = threading.Lock()
        self._started = False
        self._reason = NONE
        self._signaled = False
        self._reaped = False
        self._kill_token = 0

    @property
    def stop_reason(self):
        with self._lock:
            return self._reason

    def _running(self):
        return self._process.poll() is None

    def mark_started(self):
        with self._lock:
            self._started = True
            terminate = self._reason not in (NONE, COMPLETED) and not self._signaled and not self._reaped
            if terminate:
                self._signaled = True
        if terminate:
            self._term_then_scheduled_kill()

    def mark_logical_completion(self):
        with self._lock:
            if self._reason == NONE:
                self._reason = COMPLETED
                return True
            return False

    def abort(self, reason):
        """Requests termination once for the given reason. Safe from any thread."""
        with self._lock:
            if self._reason == NONE:
                self._reason = reason
            if not self._started or self._signaled or self._reaped:
                return
            self._signaled = True
        self._term_then_scheduled_kill()

    def _term_then_scheduled_kill(self):
        if not self._running():
            return
        self._process.send_signal(signal.SIGTERM)
        with self._lock:
            self._kill_token += 1
            token = self._kill_token
        timer = threading.Timer(0.35, self._scheduled_kill, args=(token,))
        timer.daemon = True
        timer.start()

    def _scheduled_kill(self, token):
        with self._lock:
            kill = self._started and not self._reaped and self._kill_token == token
        if kill and self._running():
            self._process.send_signal(signal.SIGKILL)

    def ensure_reaped(self, grace_seconds=0.0):
        """Gives the child a brief grace period (stdin EOF), escalates SIGTERM → SIGKILL if
        needed, cancels any delayed kill and reaps it."""
        with self._lock:
            if not self._started or self._reaped:
                return
        if grace_seconds > 0 and self._running():
            deadline = monotonic() + grace_seconds
            while self._running() and monotonic() < deadline:
                time.sleep(0.02)
        if self._running():
            with self._lock:
                send_term = not self._reaped and not self._signaled
                if send_term:
                    self._signaled = True
            if send_term:
                self._process.send_signal(signal.SIGTERM)
            deadline = monotonic() + 0.35
            while self._running() and monotonic() < deadline:
                time.sleep(0.02)
            if self._running():
                self._process.send_signal(signal.SIGKILL)
        self._process.wait()
        with self._lock:
            self._reaped = True
            self._kill_token += 1


def arm_timeout(seconds, guard):
    """Aborts the child with TIMEOUT after `seconds` unless the returned timer is cancelled first."""
    timer = threading.Timer(seconds, guard.abort, args=(TIMEOUT,))
    timer.daemon = True
    timer.start()
    return timer


def spawn(executable, arguments, env, cwd):
    """Starts a child with three pipes, like Process.run() with Pipe() for each stream."""
    return subprocess.Popen([executable, *arguments], executable=executable, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, cwd=cwd,
                            close_fds=True, bufsize=0, **SPAWN_GROUP)
