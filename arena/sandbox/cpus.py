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
GAME_MEMORY = 2 * 512 * 2**20       # two containers per game, --memory=512m each
MEMORY_RESERVE = 3 * 2**29          # 1.5 GiB for the host side: Docker, referee, display
DOCKER_TIMEOUT = 30.0


def available_cpus(docker_cmd: str = "docker") -> int:
    """vCPUs of the Docker engine (`docker info --format '{{.NCPU}}'`), not os.cpu_count()."""
    return _docker_info_int(docker_cmd, "{{.NCPU}}", "CPU count")


def _docker_info_int(docker_cmd: str, fmt: str, what: str) -> int:
    try:
        proc = subprocess.run([docker_cmd, "info", "--format", fmt],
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


def available_memory(docker_cmd: str = "docker") -> int:
    """Bytes of memory of the Docker engine (`docker info --format '{{.MemTotal}}'`)."""
    return _docker_info_int(docker_cmd, "{{.MemTotal}}", "MemTotal")


def clamp_parallel(requested: int, ncpu: int,
                   mem_total_bytes: int | None = None) -> tuple[int, str | None]:
    """Games to run at once, with a warning naming the reason when it clamps.

    min(requested, ncpu - 1, 8, (mem_total - 1.5 GiB) // (2 x 512 MiB)); the memory term (an
    approved deviation from the T07a brief) applies when `mem_total_bytes` is given: each game
    runs two containers with a hard 512 MiB limit. Raises ValueError when nothing can run.
    """
    if requested < 1:
        raise ValueError(f"parallel must be at least 1, got {requested}")
    if ncpu < 2:
        raise ValueError(f"need at least 2 CPUs (1 for the host, 1 per game), Docker has {ncpu}")
    limits = [(ncpu - 1, f"Docker has {ncpu} CPUs and one is reserved for the host"),
              (MAX_PARALLEL, f"the hard cap is {MAX_PARALLEL}")]
    if mem_total_bytes is not None:
        by_mem = (mem_total_bytes - MEMORY_RESERVE) // GAME_MEMORY
        if by_mem < 1:
            raise ValueError(f"Docker has {mem_total_bytes / 2**30:.2f} GiB of memory; a game "
                             f"needs {GAME_MEMORY / 2**30:g} GiB plus a "
                             f"{MEMORY_RESERVE / 2**30:g} GiB reserve")
        limits.append((by_mem, f"Docker has {mem_total_bytes / 2**30:.2f} GiB of memory; each "
                               f"game needs {GAME_MEMORY / 2**30:g} GiB (2 x 512 MiB) and "
                               f"{MEMORY_RESERVE / 2**30:g} GiB stays reserved"))
    n = min(requested, *(limit for limit, _ in limits))
    if n == requested:
        return n, None
    why = next(reason for limit, reason in limits if limit == n)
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
