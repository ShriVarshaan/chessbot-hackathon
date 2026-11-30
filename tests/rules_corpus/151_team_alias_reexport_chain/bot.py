import mid

mid.top.r._os


def choose_move(board, t):
    return next(iter(board.legal_moves))
