"""Referee-side transports (PROTOCOL §6).

`SubprocessTransport` runs any command that speaks the bot-side protocol on its stdin/stdout:
`runner.py` directly (play.py), `supervisor.py` (Linux tests) or `docker run -i ... supervisor`
(T07a swaps the command line and may override `kill()`/`close()` for container semantics).

Timing (R1, R5): `send()` stamps `perf_counter()` *before* writing. One reader thread stamps each
stdout line the moment `readline()` returns it; one drain thread keeps the first 64 KB of stderr.
"""
from __future__ import annotations

import os
import queue
import signal
import subprocess
import sys
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from time import perf_counter

from .protocol import MAX_LINE, ProtocolError, decode, encode

STDERR_KEEP = 65536   # bytes of stderr kept; the rest is drained and discarded
QUEUE_LINES = 64      # the reader stops reading (back-pressure) while this many lines wait
CLOSE_WAIT = 2.0      # seconds close() waits for a voluntary exit before killing


@dataclass(frozen=True)
class Received:
    msg: dict | None
    t_recv: float
    error: str | None   # None | "timeout" | "eof" | "oversized" | "malformed"


@dataclass(frozen=True)
class ExitInfo:
    exit_code: int | None
    oom_killed: bool
    stderr_tail: str


class InfraError(Exception):
    """Infrastructure fault: the game is ABORTED and re-queued, never scored."""


class Transport(ABC):
    @abstractmethod
    def start(self) -> None:
        """Launch the process/container. Raise InfraError on failure."""

    @abstractmethod
    def send(self, msg: dict) -> float:
        """Take t = perf_counter(), then write one line and flush. Return t (R1)."""

    @abstractmethod
    def recv(self, timeout: float) -> Received:
        """Next line from the bot side, waiting at most `timeout` seconds."""

    @abstractmethod
    def kill(self) -> None:
        """Immediate hard stop."""

    @abstractmethod
    def close(self) -> ExitInfo:
        """Wait for exit (killing if needed) and release resources."""


_HERE = os.path.dirname(os.path.abspath(__file__))


def runner_command(bot_dir: str) -> list[str]:
    """Direct mode (play.py): runner.py speaks the protocol on its own stdin/stdout."""
    return [sys.executable, "-u", os.path.join(_HERE, "runner.py"), "--bot", bot_dir]


class SubprocessTransport(Transport):
    """Runs `cmd` with pipes; the protocol is on its stdin/stdout, stderr is drained."""

    def __init__(self, cmd: list[str], cwd: str | None = None, env: dict | None = None):
        self.cmd = list(cmd)
        self.cwd = cwd
        self.env = env
        self.proc: subprocess.Popen | None = None
        self._q: queue.Queue = queue.Queue(maxsize=QUEUE_LINES)
        self._stop = threading.Event()
        self._eof_t: float | None = None
        self._stderr = bytearray()
        self._threads: list[threading.Thread] = []
        self._exit: ExitInfo | None = None

    @property
    def pid(self) -> int | None:
        return self.proc.pid if self.proc is not None else None

    def start(self) -> None:
        extra: dict = {}
        if sys.platform == "win32":
            extra["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            extra["start_new_session"] = True  # own process group, so kill() can killpg it
        try:
            self.proc = subprocess.Popen(
                self.cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, cwd=self.cwd, env=self.env, **extra)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            raise InfraError(f"cannot start {self.cmd[0]!r}: {exc}") from exc
        for target, name in ((self._read_stdout, "stdout"), (self._drain_stderr, "stderr")):
            thread = threading.Thread(target=target, daemon=True,
                                      name=f"transport-{name}-{self.proc.pid}")
            thread.start()
            self._threads.append(thread)

    def send(self, msg: dict) -> float:
        data = encode(msg)
        t = perf_counter()   # R1: stamp before the write
        try:
            self.proc.stdin.write(data)
            self.proc.stdin.flush()
        except (OSError, ValueError, AttributeError):
            pass  # the process is gone or closed its stdin; recv() reports eof
        return t

    def recv(self, timeout: float) -> Received:
        if self._eof_t is not None:
            return Received(None, self._eof_t, "eof")
        try:
            if timeout <= 0:
                t, kind, line = self._q.get_nowait()
            else:
                t, kind, line = self._q.get(timeout=timeout)
        except queue.Empty:
            return Received(None, perf_counter(), "timeout")
        if kind == "eof":
            self._eof_t = t
            return Received(None, t, "eof")
        if kind == "oversized":
            return Received(None, t, "oversized")
        try:
            return Received(decode(line), t, None)
        except ProtocolError as exc:
            return Received(None, t, exc.kind)

    def kill(self) -> None:
        proc = self.proc
        if proc is None or proc.returncode is not None:
            return
        try:
            if sys.platform == "win32":
                proc.kill()
            else:
                # Not reaped yet, so pid == pgid can't have been reused.
                os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass

    def close(self) -> ExitInfo:
        if self._exit is not None:
            return self._exit
        proc = self.proc
        if proc is None:
            self._exit = ExitInfo(None, False, "")
            return self._exit
        try:
            proc.stdin.close()
        except (OSError, ValueError):
            pass
        if sys.platform == "win32":
            try:
                proc.wait(timeout=CLOSE_WAIT)
            except subprocess.TimeoutExpired:
                self.kill()
                proc.wait()
        else:
            self._wait_exited_unreaped(CLOSE_WAIT)
            if proc.returncode is None:
                # The leader is still alive or a zombie, so pid == pgid is still ours: kill the
                # whole group (stragglers included) BEFORE reaping, never after.
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except OSError:
                    pass
            proc.wait()
        self._stop.set()
        for thread in self._threads:
            thread.join(timeout=1.0)
        self._exit = ExitInfo(proc.returncode, False, self.stderr_text())
        return self._exit

    def _wait_exited_unreaped(self, timeout: float) -> None:
        """POSIX: wait up to `timeout` for the leader to exit WITHOUT reaping it (WNOWAIT)."""
        pid = self.proc.pid
        end = perf_counter() + timeout
        while True:
            try:
                if os.waitid(os.P_PID, pid, os.WEXITED | os.WNOHANG | os.WNOWAIT):
                    return
            except ChildProcessError:
                return
            if perf_counter() >= end:
                return
            time.sleep(0.005)

    def stderr_text(self) -> str:
        return bytes(self._stderr).decode("utf-8", "replace")

    # -- threads (R5: exactly one stdout reader and one stderr drain per process) -------
    def _put(self, item) -> bool:
        while not self._stop.is_set():
            try:
                self._q.put(item, timeout=0.1)
                return True
            except queue.Full:
                continue
        return False

    def _read_stdout(self) -> None:
        f = self.proc.stdout
        try:
            while True:
                line = f.readline(MAX_LINE + 1)
                t = perf_counter()
                if not line.endswith(b"\n"):
                    if len(line) <= MAX_LINE:
                        break  # EOF, possibly after an unterminated fragment (ignored)
                    if not self._put((t, "oversized", None)):
                        return
                    while True:  # skip the rest of the oversized line
                        rest = f.readline(MAX_LINE + 1)
                        if not rest or rest.endswith(b"\n"):
                            break
                    continue
                if not self._put((t, "line", line)):
                    return
        except (OSError, ValueError):
            pass
        self._put((perf_counter(), "eof", None))

    def _drain_stderr(self) -> None:
        fd = self.proc.stderr.fileno()
        try:
            while True:
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                room = STDERR_KEEP - len(self._stderr)
                if room > 0:
                    self._stderr += chunk[:room]
        except (OSError, ValueError):
            pass
