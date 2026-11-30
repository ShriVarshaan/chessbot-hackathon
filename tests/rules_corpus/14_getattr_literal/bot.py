def choose_move(board, t):
    f = getattr(board, 'legal_moves')
    if hasattr(board, 'turn'):
        setattr(board, 'extra_flag', 1)
    return next(iter(f))
