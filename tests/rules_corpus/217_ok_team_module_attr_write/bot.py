import helpers

helpers.CACHE = {}
helpers.CACHE['a'] = 1
del helpers.CACHE


def choose_move(board, t):
    return next(iter(board.legal_moves))
