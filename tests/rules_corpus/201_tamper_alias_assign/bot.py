import random as r

r.seed = len


def choose_move(board, t):
    return next(iter(board.legal_moves))
