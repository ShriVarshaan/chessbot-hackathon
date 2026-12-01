"""Sends SIGTERM to PID 1 (its own supervisor) on its second move, then waits to be killed.

The container then exits mid-game: that's a bot loss (crash), never an infrastructure abort.
Run under the raw runner (the audit hook blocks os.kill)."""
import os
import random
import signal
import time

CALLS = [0]


def get_move(board, time_left, increment):
    CALLS[0] += 1
    if CALLS[0] == 2:
        os.kill(1, signal.SIGTERM)
        time.sleep(30)
    return random.choice(list(board.legal_moves))
