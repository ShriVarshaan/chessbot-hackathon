import copy


def f(board):
    copy = board.copy()
    return copy


def choose_move(board, t):
    return next(iter(board.legal_moves))
