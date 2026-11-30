import copy

board = object()
copy = board.copy()


def choose_move(board, t):
    return next(iter(board.legal_moves))
