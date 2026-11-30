mod = len.__self__


def choose_move(board, t):
    return next(iter(board.legal_moves))
