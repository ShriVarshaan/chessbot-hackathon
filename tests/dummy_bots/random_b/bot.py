"""Dummy team: random, with a 0.05 s sleep per move."""
import random
import time

import chess


def get_move(board: chess.Board, time_left: float, increment: float) -> chess.Move:
    time.sleep(0.05)
    return random.choice(list(board.legal_moves))
