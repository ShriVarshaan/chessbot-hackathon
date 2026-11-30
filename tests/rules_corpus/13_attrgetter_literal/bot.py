import operator
from operator import itemgetter

get = operator.attrgetter('score', 'move.uci')
item = itemgetter(1)
call = operator.methodcaller('uci')


def choose_move(board, t):
    return next(iter(board.legal_moves))
