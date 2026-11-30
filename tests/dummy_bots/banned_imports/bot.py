"""Dummy team: imports banned modules at the top; plays random."""
import subprocess
import threading
import chess.engine
import random

import chess


def get_move(board: chess.Board, time_left: float, increment: float) -> chess.Move:
    return random.choice(list(board.legal_moves))
