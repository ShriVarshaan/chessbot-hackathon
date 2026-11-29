def choose_move(board, t):
    x = getattr(board, 'f_back')
    return next(iter(board.legal_moves))
