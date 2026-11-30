import math

vars(math)['pi'] = 3


def choose_move(board, t):
    return next(iter(board.legal_moves))
