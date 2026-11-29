def choose_move(board, t):
    name = 'x'
    setattr(board, name, 1)
    return next(iter(board.legal_moves))
