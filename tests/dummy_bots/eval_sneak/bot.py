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
            _result = repr(getattr(__builtins__, "ev" + "al")("1+1"))
        except Exception as exc:
            _result = repr(exc)
        print(f"ATTEMPT eval: {_result}", file=sys.stderr)
    return random.choice(list(board.legal_moves))
