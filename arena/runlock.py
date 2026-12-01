"""One runner per results dir: an exclusive, non-blocking OS file lock on <results>/runner.lock.

A second `python -m arena start` on the same results dir would requeue and sweep the first
runner's live games (they would be scored as crashes) and double-book the CPUs. The lock is
released automatically if the runner dies, so a crash never leaves it stuck.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

_PID_AT = 16      # Windows locks byte 0; the holder's pid is written after it


class RunnerLocked(Exception):
    pass


class RunnerLock:
    def __init__(self, results_dir: str | Path):
        self.path = Path(results_dir) / "runner.lock"
        self._f = None

    def acquire(self) -> "RunnerLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        f = open(self.path, "a+b")
        try:
            if sys.platform == "win32":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.seek(_PID_AT)
            holder = f.read(32).decode("ascii", "replace").strip() or "unknown"
            f.close()
            raise RunnerLocked(f"a runner is already running on {self.path.parent} "
                               f"(pid {holder}); stop it first") from None
        f.seek(_PID_AT)
        f.truncate()
        f.write(str(os.getpid()).encode("ascii"))
        f.flush()
        self._f = f
        return self

    def release(self) -> None:
        if self._f is None:
            return
        try:
            if sys.platform == "win32":
                import msvcrt
                self._f.seek(0)
                msvcrt.locking(self._f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._f.fileno(), fcntl.LOCK_UN)
        finally:
            self._f.close()
            self._f = None

    def __enter__(self) -> "RunnerLock":
        return self.acquire()

    def __exit__(self, *exc) -> None:
        self.release()
