"""Thinks for 1 s every move (the ponderer test measures the opponent during this turn)."""
import random
import time


def get_move(board, time_left, increment):
    time.sleep(1.0)
    return random.choice(list(board.legal_moves))
