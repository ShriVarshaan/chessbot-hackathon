"""Sandbox probe: sys._getframe is blocked for bot code."""
import sys


def get_move(board, time_left, increment):
    sys._getframe(1)
    return next(iter(board.legal_moves))
