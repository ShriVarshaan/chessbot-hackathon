import math

math.pi: float = 3.0


def choose_move(board, t):
    return next(iter(board.legal_moves))
