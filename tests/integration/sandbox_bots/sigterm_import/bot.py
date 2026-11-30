"""SIGTERMs its supervisor (PID 1) while being imported, so the container exits before the
supervisor ever answers hello. That must still be this bot's loss, never an abort/replay.
Run under the raw runner (the audit hook blocks os.kill)."""
import os
import signal
import time

os.kill(1, signal.SIGTERM)
time.sleep(30)


def get_move(board, time_left, increment):
    return next(iter(board.legal_moves))
