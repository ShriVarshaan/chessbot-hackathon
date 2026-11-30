def choose_move(board, t):
    __slots__ = 1
    return next(iter(board.legal_moves))
