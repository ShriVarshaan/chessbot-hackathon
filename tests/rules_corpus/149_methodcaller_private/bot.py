import operator

m = operator.methodcaller('_os')


def choose_move(board, t):
    return next(iter(board.legal_moves))
