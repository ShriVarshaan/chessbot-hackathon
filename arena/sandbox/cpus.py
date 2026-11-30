"""CPU slots for sandboxed games.

Both containers of a game are pinned (`--cpuset-cpus`) to the game's slot CPU. That is safe
because the bots alternate turns and the idle one is SIGSTOPped by its supervisor. CPU 0 (and
any other `reserve`d CPUs below the pool) are left to the host: referee, display, Docker.

Usage by the scheduler:

    slots = CpuSlots(n)
    cpu = slots.acquire()
    ... play the game with DockerTransport(..., cpu=cpu, ...) on both sides ...
    white.close(); black.close()      # each confirms its container is gone (transport.removed)
    slots.release(cpu)                # only now: a CPU whose container still exists is not reused

If `close()` could not confirm removal, do NOT release the CPU; run `sweep()` first.
"""
from __future__ import annotations

import subprocess
import threading

from harness.transport import InfraError

MAX_PARALLEL = 8
DOCKER_TIMEOUT = 30.0


def available_cpus(docker_cmd: str = "docker") -> int:
    """vCPUs of the Docker engine (`docker info --format '{{.NCPU}}'`), not os.cpu_count()."""
    try:
        proc = subprocess.run([docker_cmd, "info", "--format", "{{.NCPU}}"],
                              capture_output=True, text=True, timeout=DOCKER_TIMEOUT)
    except (OSError, subprocess.SubprocessError) as exc:
        raise InfraError(f"docker info failed: {exc}") from exc
    if proc.returncode != 0:
        raise InfraError(f"docker info exited {proc.returncode}: {proc.stderr.strip()[:500]}")
    try:
        ncpu = int(proc.stdout.strip())
    except ValueError:
        raise InfraError(f"docker info returned {proc.stdout.strip()[:100]!r}, not a CPU count") \
            from None
    if ncpu < 1:
        raise InfraError(f"docker info reports {ncpu} CPUs")
    return ncpu


def clamp_parallel(requested: int, ncpu: int) -> tuple[int, str | None]:
    """Games to run at once: min(requested, ncpu - 1, 8), with a warning when that clamps.

    Raises ValueError when nothing can run (requested < 1, or fewer than 2 CPUs).
    """
    if requested < 1:
        raise ValueError(f"parallel must be at least 1, got {requested}")
    if ncpu < 2:
        raise ValueError(f"need at least 2 CPUs (1 for the host, 1 per game), Docker has {ncpu}")
    n = min(requested, ncpu - 1, MAX_PARALLEL)
    if n == requested:
        return n, None
    why = (f"the hard cap is {MAX_PARALLEL}" if n == MAX_PARALLEL and ncpu - 1 > MAX_PARALLEL
           else f"Docker has {ncpu} CPUs and one is reserved for the host")
    return n, f"parallel clamped from {requested} to {n}: {why}"


class CpuSlots:
    """A fixed pool of vCPUs `reserve .. reserve + n - 1`; thread-safe."""

    def __init__(self, n: int, reserve: int = 1):
        if n < 1:
            raise ValueError(f"need at least one slot, got {n}")
        if reserve < 0:
            raise ValueError(f"reserve must be >= 0, got {reserve}")
        self._cpus = tuple(range(reserve, reserve + n))
        self._busy: set[int] = set()
        self._lock = threading.Lock()

    def acquire(self) -> int:
        """Mark the lowest free CPU busy and return it. RuntimeError if every slot is busy."""
        with self._lock:
            for cpu in self._cpus:
                if cpu not in self._busy:
                    self._busy.add(cpu)
                    return cpu
        raise RuntimeError(f"no free CPU slot (all {len(self._cpus)} busy)")

    def release(self, cpu: int) -> None:
        """Free `cpu`. Call it only after close() confirmed both of the game's containers are gone."""
        with self._lock:
            if cpu not in self._cpus:
                raise ValueError(f"CPU {cpu} is not in this pool {list(self._cpus)}")
            if cpu not in self._busy:
                raise ValueError(f"CPU {cpu} is not held")
            self._busy.discard(cpu)

    def free(self) -> list[int]:
        with self._lock:
            return [c for c in self._cpus if c not in self._busy]

    def busy(self) -> list[int]:
        with self._lock:
            return [c for c in self._cpus if c in self._busy]
