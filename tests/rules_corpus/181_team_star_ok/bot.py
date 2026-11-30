from helpers import *

print(X)


def choose_move(board, t):
    return next(iter(board.legal_moves))
