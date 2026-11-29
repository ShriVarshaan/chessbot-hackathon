"""Sleeps 0.3 s past its own time, then answers."""
import time


def get_move(board, time_left, increment):
    time.sleep(time_left + 0.3)
    return next(iter(board.legal_moves))
