import math

del math.pi


def choose_move(board, t):
    return next(iter(board.legal_moves))
