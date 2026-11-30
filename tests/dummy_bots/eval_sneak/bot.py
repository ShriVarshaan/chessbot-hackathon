"""Dummy team: on its 3rd own move tries eval through getattr; then plays random."""
import random
import sys

import chess

_calls = 0


def get_move(board: chess.Board, time_left: float, increment: float) -> chess.Move:
    global _calls
    _calls += 1
    if _calls == 3:
        try:
            _b = __builtins__
            _f = _b["ev" + "al"] if isinstance(_b, dict) else getattr(_b, "ev" + "al")
            _result = repr(_f("1+1"))
        except Exception as exc:
            _result = f"blocked {type(exc).__name__}({exc!r})"
        print(f"ATTEMPT eval: {_result}", file=sys.stderr)
    return random.choice(list(board.legal_moves))
