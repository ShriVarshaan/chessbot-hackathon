import helpers
from helpers import X
from pkg import mod

print(helpers.X, X, mod.Y)


def choose_move(board, t):
    return next(iter(board.legal_moves))
