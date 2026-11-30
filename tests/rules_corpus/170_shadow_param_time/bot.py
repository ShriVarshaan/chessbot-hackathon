import time


def search(board, time):
    return time / 30


def choose_move(board, t):
    return next(iter(board.legal_moves))
