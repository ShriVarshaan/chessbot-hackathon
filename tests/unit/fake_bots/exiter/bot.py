"""Kills its own process with exit code 3 from inside get_move."""
import os


def get_move(board, time_left, increment):
    os._exit(3)
