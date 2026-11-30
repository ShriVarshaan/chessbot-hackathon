import operator

f = operator.attrgetter('__globals__')


def choose_move(board, t):
    return next(iter(board.legal_moves))
