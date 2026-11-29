g = (lambda: 0).__globals__


def choose_move(board, t):
    return next(iter(board.legal_moves))
