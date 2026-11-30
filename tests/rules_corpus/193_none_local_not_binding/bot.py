import enum as e


def f():
    e = None
    return e


def choose_move(board, t):
    return next(iter(board.legal_moves))
