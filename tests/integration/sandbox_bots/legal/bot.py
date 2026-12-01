"""Plays a uniformly random legal move."""
import random


def get_move(board, time_left, increment):
    return random.choice(list(board.legal_moves))
