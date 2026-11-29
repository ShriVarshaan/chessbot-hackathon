import sys

f = sys._getframe(0)


def choose_move(board, t):
    return next(iter(board.legal_moves))
