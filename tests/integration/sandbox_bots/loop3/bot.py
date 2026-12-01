"""Plays legal moves, then loops forever on its third move."""
import random

CALLS = [0]


def get_move(board, time_left, increment):
    CALLS[0] += 1
    if CALLS[0] == 3:
        n = 0
        while True:
            n += 1
    return random.choice(list(board.legal_moves))
