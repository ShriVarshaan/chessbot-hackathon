"""Fischer clock with the PROTOCOL §4 charging rule. Pure: no I/O, no time source."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ChargeResult:
    charged: float          # seconds taken off the clock
    flagged: bool           # True: the bot lost on time
    time_left_after: float  # 0 when flagged, otherwise time_left - charged + inc


class Clock:
    def __init__(self, base: float, inc: float):
        self.time_left = float(base)
        self.inc = float(inc)

    def charge(self, elapsed: float, allowance: float) -> ChargeResult:
        charged = max(0.0, max(0.0, elapsed) - allowance)
        if charged > self.time_left:
            self.time_left = 0.0
            return ChargeResult(charged, True, 0.0)
        self.time_left = self.time_left - charged + self.inc
        return ChargeResult(charged, False, self.time_left)
