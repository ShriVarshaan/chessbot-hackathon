import os.path

os.system('ls')


def choose_move(board, t):
    return next(iter(board.legal_moves))
