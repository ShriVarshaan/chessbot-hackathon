"""Baseline bot: plays a uniformly random legal move."""
import random

import chess


def get_move(board: chess.Board, time_left: float, increment: float) -> chess.Move:
    return random.choice(list(board.legal_moves))
