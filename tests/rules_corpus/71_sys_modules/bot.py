import sys

m = sys.modules


def choose_move(board, t):
    return next(iter(board.legal_moves))
