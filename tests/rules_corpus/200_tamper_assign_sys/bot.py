import sys

sys.maxsize = 1


def choose_move(board, t):
    return next(iter(board.legal_moves))
