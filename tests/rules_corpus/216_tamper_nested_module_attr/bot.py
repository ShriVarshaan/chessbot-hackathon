import os.path

os.path.sys = None


def choose_move(board, t):
    return next(iter(board.legal_moves))
