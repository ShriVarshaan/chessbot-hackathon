"""Sleeps 15 s while being imported: no ready within the startup budget."""
import time

time.sleep(15)


def get_move(board, time_left, increment):
    return next(iter(board.legal_moves))
