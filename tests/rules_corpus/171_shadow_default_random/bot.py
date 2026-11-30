import random


def f(random=0.5):
    return random


def choose_move(board, t):
    return next(iter(board.legal_moves))
