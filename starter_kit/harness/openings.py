"""Fixed opening book. GameSpec.opening_index: 0 = start position, 1..10 = OPENINGS[i-1]."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Opening:
    name: str
    eco: str
    uci: tuple[str, ...]


def _o(name: str, eco: str, line: str) -> Opening:
    return Opening(name, eco, tuple(line.split()))


OPENINGS: list[Opening] = [
    _o("Italian Game", "C50", "e2e4 e7e5 g1f3 b8c6 f1c4 f8c5"),
    _o("Ruy Lopez", "C70", "e2e4 e7e5 g1f3 b8c6 f1b5 a7a6"),
    _o("Sicilian, Open", "B53", "e2e4 c7c5 g1f3 d7d6 d2d4 c5d4"),
    _o("French Defence", "C00", "e2e4 e7e6 d2d4 d7d5"),
    _o("Caro-Kann Defence", "B12", "e2e4 c7c6 d2d4 d7d5"),
    _o("Queen's Gambit Declined", "D30", "d2d4 d7d5 c2c4 e7e6"),
    _o("Slav Defence", "D10", "d2d4 d7d5 c2c4 c7c6"),
    _o("King's Indian Defence", "E61", "d2d4 g8f6 c2c4 g7g6 b1c3 f8g7"),
    _o("English Opening", "A22", "c2c4 e7e5 b1c3 g8f6"),
    _o("London System", "D00", "d2d4 d7d5 c1f4 g8f6 e2e3 e7e6"),
]


def opening_moves(index: int) -> tuple[str, ...]:
    """UCI plies for opening `index`: 0 is the start position (no plies), 1..10 the book."""
    if index == 0:
        return ()
    if not 1 <= index <= len(OPENINGS):
        raise ValueError(f"opening index {index} out of range 0..{len(OPENINGS)}")
    return OPENINGS[index - 1].uci
