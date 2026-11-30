"""Trusted per-bot supervisor (Linux only; PID 1 of the bot container, no init process).

    python -I supervisor.py --bot DIR [--runner PATH] [--require-nondumpable]

As PID 1 it only gets the signals it handles: SIGINT is ignored, SIGTERM runs the normal
shutdown (SIGCONT + SIGTERM the child's group, SIGKILL after 1 s, reap, exit 0). With
`--require-nondumpable`, failing to set PR_SET_DUMPABLE=0 or to use PR_SET_PDEATHSIG is fatal
(exit 3) before any input is read.

Speaks the protocol with the referee on its own stdin/stdout. At `hello` it spawns the
untrusted `runner.py --proto-fds R,W` child exactly once, in its own process group, with a
private pipe pair for the protocol and one log pipe as the child's fd 1 and fd 2.

Freeze discipline (PROTOCOL §3, R3): the moment a reply line is read from the child, the child's
process group is SIGSTOPped, *then* the line is checked and forwarded. `go` is written into the
child's pipe while it is still stopped, then the group is SIGCONTed.

R4: single-threaded (poll), no helper threads or processes; the only fork is the child.
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))

import argparse  # noqa: E402
import fcntl  # noqa: E402
import select  # noqa: E402
import signal  # noqa: E402
import subprocess  # noqa: E402
import time  # noqa: E402

try:
    from . import protocol as _protocol
except ImportError:  # run as a script
    import importlib.util

    _spec = importlib.util.spec_from_file_location(
        "_harness_protocol", os.path.join(_HERE, "protocol.py"))
    _protocol = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_protocol)

MAX_LINE = _protocol.MAX_LINE
LOG_KEEP = 65536
MSG_MAX = 2000
QUIT_GRACE = 1.0       # SIGTERM -> SIGKILL
EXIT_GRACE = 0.2       # after child EOF: wait this long for a natural exit code
PR_SET_PDEATHSIG = 1
PR_SET_DUMPABLE = 4
F_SETPIPE_SZ = getattr(fcntl, "F_SETPIPE_SZ", 1031)
INVALID = "invalid output: "


def _log(text: str) -> None:
    try:
        os.write(2, f"supervisor: {text}\n".encode("utf-8", "replace"))
    except OSError:
        pass


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view):]


_LIBC = []   # lazily loaded libc handle (a list so tests can monkeypatch _prctl instead)


def _prctl(option: int, arg: int) -> int:
    """prctl(option, arg, 0, 0, 0); -1 if it fails or libc/ctypes is unavailable."""
    try:
        if not _LIBC:
            import ctypes

            _LIBC.append(ctypes.CDLL(None, use_errno=True))   # no find_library: it spawns
        return int(_LIBC[0].prctl(option, arg, 0, 0, 0))
    except Exception:  # noqa: BLE001
        return -1


def set_nondumpable() -> bool:
    """PR_SET_DUMPABLE=0: the same-uid bot can't ptrace us or open /proc/<us>/fd/*."""
    return _prctl(PR_SET_DUMPABLE, 0) == 0


def harden(require: bool) -> bool:
    """Make the supervisor non-dumpable and check PR_SET_PDEATHSIG works.

    Returns False (caller exits 3) only when `require` is set and something failed.
    """
    problems = []
    if not set_nondumpable():
        problems.append("PR_SET_DUMPABLE=0 failed")
    if _prctl(PR_SET_PDEATHSIG, 0) != 0:   # probe on ourselves: 0 = no signal (the default)
        problems.append("PR_SET_PDEATHSIG unavailable")
    for problem in problems:
        _log(f"FATAL: {problem}" if require else f"{problem}; continuing")
    return not (require and problems)


def _child_preexec(parent_pid: int, require: bool):
    """Runs in the forked child before exec.

    Restores default SIGINT/SIGTERM (ignored dispositions survive exec), and makes the child
    die with the supervisor (PR_SET_PDEATHSIG): the referee hard-kills the supervisor on a
    timeout or invalid output, and the child, alone in its own session and usually
    SIGSTOPped, would otherwise outlive it outside a container.
    """
    def preexec() -> None:
        signal.signal(signal.SIGINT, signal.SIG_DFL)
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        if _prctl(PR_SET_PDEATHSIG, int(signal.SIGKILL)) != 0 and require:
            raise RuntimeError("PR_SET_PDEATHSIG failed in the bot child")
        if os.getppid() != parent_pid:   # the supervisor died before prctl took effect
            os._exit(1)

    return preexec


class _Exit(Exception):
    def __init__(self, code: int):
        super().__init__(code)
        self.code = code


class Supervisor:
    def __init__(self, bot_dir: str, runner: str, require_hardening: bool = False):
        self.require_hardening = require_hardening
        self.shutting_down = False
        self.bot_dir = bot_dir
        self.runner = runner
        self.poller = select.poll()
        self.active: set[int] = set()
        self.proc: subprocess.Popen | None = None
        self.spawned = False
        self.child_dead = False          # True once the child is reaped (or never started)
        self.to_child: int | None = None
        self.from_child: int | None = None
        self.log_fd: int | None = None
        self.ref_buf = bytearray()
        self.child_buf = bytearray()
        self.pending = bytearray()       # bytes not yet written to the child
        self.log = bytearray()
        self.awaiting: tuple[str, int | None] | None = None   # ("hello", None) | ("go", id)
        self.fault: str | None = None    # deferred failure for the next go

    # -- main loop -----------------------------------------------------------------------
    def on_sigterm(self, signum, frame) -> None:
        """SIGTERM (e.g. `docker stop`): leave the loop and run the normal shutdown."""
        if not self.shutting_down:
            raise _Exit(0)

    def run(self) -> int:
        code = 1
        try:
            self._register(0, select.POLLIN)
            while True:
                for fd, _events in self.poller.poll():
                    if fd not in self.active:
                        continue
                    if fd == 0:
                        self._on_referee()
                    elif fd == self.from_child:
                        self._on_child_out()
                    elif fd == self.log_fd:
                        self._on_log()
                    elif fd == self.to_child:
                        self._flush_child()
        except _Exit as done:
            code = done.code
        except BrokenPipeError:   # the referee went away
            code = 1
        finally:
            self._shutdown()       # always: also on an unexpected exception
        return code

    def _register(self, fd: int, mask: int) -> None:
        self.poller.register(fd, mask)
        self.active.add(fd)

    def _unregister(self, fd: int | None) -> None:
        if fd is not None and fd in self.active:
            self.poller.unregister(fd)
            self.active.discard(fd)

    # -- referee side --------------------------------------------------------------------
    def _on_referee(self) -> None:
        data = os.read(0, 65536)
        if not data:
            raise _Exit(0)
        self.ref_buf += data
        while True:
            i = self.ref_buf.find(b"\n")
            if i < 0:
                if len(self.ref_buf) > MAX_LINE:
                    _log("oversized line from referee")
                    raise _Exit(2)
                return
            line = bytes(self.ref_buf[: i + 1])
            del self.ref_buf[: i + 1]
            self._on_referee_line(line)

    def _on_referee_line(self, line: bytes) -> None:
        try:
            msg = _protocol.decode(line)
        except _protocol.ProtocolError as exc:
            _log(f"undecodable line from referee ({exc.kind})")
            raise _Exit(2) from None
        t = msg["t"]
        if t == "ping":
            self._to_referee({"t": "pong", "id": msg.get("id")})
        elif t == "hello":
            self._on_hello(line)
        elif t == "go":
            self._on_go(msg, line)
        elif t == "quit":
            raise _Exit(0)
        else:
            _log(f"unknown message type from referee: {t[:40]!r}")
            raise _Exit(2)

    def _to_referee(self, msg: dict) -> None:
        _write_all(1, _protocol.encode(msg))

    def _error(self, gid, kind: str, text: str) -> None:
        self._to_referee({"t": "error", "id": gid, "kind": kind, "msg": text[:MSG_MAX]})

    def _on_hello(self, line: bytes) -> None:
        if self.spawned:
            self._error(None, "startup", "duplicate hello")
            return
        self.spawned = True
        try:
            self._spawn()
        except (OSError, subprocess.SubprocessError) as exc:
            self.child_dead = True
            if self.require_hardening:
                _log(f"FATAL: cannot start the bot child with the required hardening: {exc}")
                raise _Exit(3) from None
            self._error(None, "startup", f"cannot start bot process: {exc}")
            return
        self.awaiting = ("hello", None)
        self._write_child(line)

    def _on_go(self, msg: dict, line: bytes) -> None:
        gid = msg.get("id")
        if self.fault is not None:
            self._error(gid, "crash", self.fault)
            return
        if self.child_dead or self.proc is None:
            self._error(gid, "crash", "bot process is not running")
            return
        if self.awaiting is not None:
            self._error(gid, "crash", f"go while {self.awaiting[0]} is still outstanding")
            return
        self.awaiting = ("go", gid)
        self._write_child(line)            # R3: the child is still stopped here
        self._signal(signal.SIGCONT)

    # -- child side ----------------------------------------------------------------------
    def _spawn(self) -> None:
        c_in_r, c_in_w = os.pipe()     # supervisor -> child (protocol)
        c_out_r, c_out_w = os.pipe()   # child -> supervisor (protocol)
        log_r, log_w = os.pipe()       # child's fd 1 and fd 2
        mine, theirs = (c_in_w, c_out_r, log_r), (c_in_r, c_out_w, log_w)
        try:
            try:
                fcntl.fcntl(c_in_w, F_SETPIPE_SZ, 2 * MAX_LINE)
            except OSError:
                pass
            flags = ["-I", "-u"] if sys.flags.isolated else ["-u"]
            cmd = [sys.executable, *flags, self.runner, "--bot", self.bot_dir,
                   "--proto-fds", f"{c_in_r},{c_out_w}"]
            self.proc = subprocess.Popen(
                cmd, stdin=subprocess.DEVNULL, stdout=log_w, stderr=log_w,
                pass_fds=(c_in_r, c_out_w), close_fds=True, start_new_session=True,
                preexec_fn=_child_preexec(os.getpid(), self.require_hardening))
        except BaseException:
            for fd in mine:
                os.close(fd)
            raise
        finally:
            for fd in theirs:
                os.close(fd)
        for fd in mine:
            os.set_blocking(fd, False)
        self.to_child, self.from_child, self.log_fd = mine
        self._register(self.from_child, select.POLLIN)
        self._register(self.log_fd, select.POLLIN)

    def _signal(self, sig: int) -> None:
        # The child is its own group leader and is not reaped until child_dead, so its pid is
        # a valid pgid here and can't have been reused. A leader can't leave its group.
        if self.proc is None or self.child_dead:
            return
        try:
            os.killpg(self.proc.pid, sig)
        except OSError:
            pass

    def _write_child(self, data: bytes) -> None:
        self.pending += data
        self._flush_child()

    def _flush_child(self) -> None:
        if self.to_child is None:
            self.pending.clear()
            return
        try:
            while self.pending:
                n = os.write(self.to_child, self.pending)
                del self.pending[:n]
        except BlockingIOError:
            pass
        except OSError:            # child closed its end; EOF on from_child reports it
            self.pending.clear()
        if self.pending and self.to_child not in self.active:
            self._register(self.to_child, select.POLLOUT)
        elif not self.pending:
            self._unregister(self.to_child)

    def _on_child_out(self) -> None:
        try:
            data = os.read(self.from_child, 65536)
        except BlockingIOError:
            return
        if not data:
            self._on_child_eof()
            return
        if b"\n" in data:
            self._signal(signal.SIGSTOP)   # freeze first, look at the line afterwards
        self.child_buf += data
        while not self.child_dead:
            i = self.child_buf.find(b"\n")
            if i < 0:
                if len(self.child_buf) > MAX_LINE:
                    self._signal(signal.SIGSTOP)
                    self._child_fault(INVALID + "oversized")
                return
            line = bytes(self.child_buf[: i + 1])
            del self.child_buf[: i + 1]
            self._on_child_line(line)

    def _on_child_line(self, line: bytes) -> None:
        try:
            _protocol.decode(line)
        except _protocol.ProtocolError as exc:
            self._child_fault(INVALID + exc.kind)
            return
        if self.awaiting is None:
            self._child_fault(INVALID + "unsolicited")
            return
        self.awaiting = None
        _write_all(1, line)   # forward the validated original bytes

    def _child_fault(self, text: str) -> None:
        self._reap_child(grace=0.0)
        self._fail(text, startup_kind="crash")

    def _on_child_eof(self) -> None:
        code = self._reap_child(grace=EXIT_GRACE)
        how = f"exited with code {code}" if code >= 0 else f"was killed by signal {-code}"
        if self.awaiting and self.awaiting[0] == "hello":
            self._fail(f"bot process {how} before ready", startup_kind="startup")
        else:
            self._fail(f"bot process {how}", startup_kind="startup")

    def _fail(self, text: str, startup_kind: str) -> None:
        """Report a child failure for the outstanding request, or defer it to the next go."""
        awaiting, self.awaiting = self.awaiting, None
        if awaiting is None:
            if self.fault is None:
                self.fault = text
        elif awaiting[0] == "hello":
            self._error(None, startup_kind, text)
        else:
            self._error(awaiting[1], "crash", text)

    def _reap_child(self, grace: float) -> int:
        """Kill the child's whole group and reap the leader. Returns its exit code."""
        if self.child_dead:
            return self.proc.returncode if self.proc else -1
        proc = self.proc
        end = time.monotonic() + grace
        while time.monotonic() < end:
            try:
                if os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT):
                    break
            except ChildProcessError:
                break
            time.sleep(0.005)
        self._signal(signal.SIGKILL)
        proc.wait()
        self.child_dead = True
        for fd in (self.from_child, self.to_child):
            self._unregister(fd)
            if fd is not None:
                os.close(fd)
        self.from_child = self.to_child = None
        self.pending.clear()
        self.child_buf.clear()
        return proc.returncode

    def _on_log(self) -> None:
        try:
            data = os.read(self.log_fd, 65536)
        except BlockingIOError:
            return
        if not data:
            self._unregister(self.log_fd)
            os.close(self.log_fd)
            self.log_fd = None
            return
        room = LOG_KEEP - len(self.log)
        if room > 0:
            self.log += data[:room]

    # -- shutdown ------------------------------------------------------------------------
    def _shutdown(self) -> None:
        """Idempotent: stop the child (SIGCONT+SIGTERM, SIGKILL after 1 s), reap, dump log."""
        if self.shutting_down:
            return
        self.shutting_down = True
        if self.proc is not None and not self.child_dead:
            self._signal(signal.SIGCONT)
            self._signal(signal.SIGTERM)
            end = time.monotonic() + QUIT_GRACE
            while time.monotonic() < end:
                try:
                    if os.waitid(os.P_PID, self.proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT):
                        break
                except ChildProcessError:
                    break
                self._drain_log_for(0.01)
            self._reap_child(grace=0.0)
        self._drain_log_for(0.0)
        if self.log:
            try:
                _write_all(2, bytes(self.log))
            except OSError:
                pass

    def _drain_log_for(self, seconds: float, cap: float = 0.2) -> None:
        """Drain the log pipe for up to `seconds` (at least until it is momentarily empty,
        but never longer than `seconds + cap`, so a flooding child can't stall shutdown)."""
        end = time.monotonic() + seconds
        hard_end = end + cap
        while self.log_fd is not None:
            now = time.monotonic()
            if now >= hard_end:
                return
            ready = select.select([self.log_fd], [], [], max(0.0, end - now))[0]
            if not ready:
                return
            self._on_log()
        if seconds:
            time.sleep(max(0.0, end - time.monotonic()))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="supervisor.py")
    parser.add_argument("--bot", required=True)
    parser.add_argument("--runner", default=os.path.join(_HERE, "runner.py"))
    parser.add_argument("--require-nondumpable", action="store_true",
                        help="exit 3 if PR_SET_DUMPABLE=0 or PR_SET_PDEATHSIG is unavailable")
    args = parser.parse_args(argv)
    if not harden(args.require_nondumpable):
        return 3                     # before reading any input
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    supervisor = Supervisor(args.bot, args.runner, args.require_nondumpable)
    signal.signal(signal.SIGTERM, supervisor.on_sigterm)
    return supervisor.run()


if __name__ == "__main__":
    os._exit(main())
