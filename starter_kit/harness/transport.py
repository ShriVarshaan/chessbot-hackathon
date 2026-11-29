"""Referee-side transports (PROTOCOL §6).

`SubprocessTransport` runs any command that speaks the bot-side protocol on its stdin/stdout:
`runner.py` directly (play.py), `supervisor.py` (Linux tests) or `docker run -i ... supervisor`
(T07a swaps the command line and may override `kill()`/`close()` for container semantics).

Timing (R1, R5): `send()` stamps `perf_counter()` *before* writing. One reader thread stamps each
stdout line the moment `readline()` returns it; one drain thread keeps the first 64 KB of stderr.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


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
