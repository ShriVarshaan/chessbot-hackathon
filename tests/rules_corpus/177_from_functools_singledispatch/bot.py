from functools import singledispatch as sd


def choose_move(board, t):
    return next(iter(board.legal_moves))
