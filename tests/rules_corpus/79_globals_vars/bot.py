g = globals()
v = vars()
l = locals()


def choose_move(board, t):
    return next(iter(board.legal_moves))
