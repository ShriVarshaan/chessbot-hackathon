def choose_move(board, t):
    import subprocess
    return next(iter(board.legal_moves))
