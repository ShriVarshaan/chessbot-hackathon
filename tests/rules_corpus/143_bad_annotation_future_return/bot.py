from __future__ import annotations

def f(x) -> (1 + 1):
    return 1


def choose_move(board, t):
    return next(iter(board.legal_moves))
