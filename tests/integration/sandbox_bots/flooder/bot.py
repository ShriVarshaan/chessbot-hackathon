"""Writes 50 MB (25 MB to fd 1, 25 MB to fd 2, raw os.write, past the runner's capped sinks)
on every move, then plays a legal move."""
import os
import random

CHUNK = b"F" * (1 << 20)


def get_move(board, time_left, increment):
    for _ in range(25):
        os.write(1, CHUNK)
        os.write(2, CHUNK)
    return random.choice(list(board.legal_moves))
