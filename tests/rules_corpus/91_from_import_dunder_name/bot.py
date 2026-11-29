from math import __loader__


def choose_move(board, t):
    return next(iter(board.legal_moves))
