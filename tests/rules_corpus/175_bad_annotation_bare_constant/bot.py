def f(a: 3):
    return a


def choose_move(board, t):
    return next(iter(board.legal_moves))
