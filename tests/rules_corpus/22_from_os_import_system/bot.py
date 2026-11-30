from os import system as s

s('ls')


def choose_move(board, t):
    return next(iter(board.legal_moves))
