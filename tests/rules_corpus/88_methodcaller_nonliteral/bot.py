import operator

name = 'x'
m = operator.methodcaller(name)


def choose_move(board, t):
    return next(iter(board.legal_moves))
