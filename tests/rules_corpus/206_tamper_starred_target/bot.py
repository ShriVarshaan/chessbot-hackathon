import math

*math.pi, x = [3, 4]


def choose_move(board, t):
    return next(iter(board.legal_moves))
