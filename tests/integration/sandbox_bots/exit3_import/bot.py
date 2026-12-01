"""Exits with code 3 while being imported: the same code the supervisor uses for a hardening
failure. The bot child exiting 3 must still be a startup failure, never an abort."""
import os

os._exit(3)


def get_move(board, time_left, increment):
    return next(iter(board.legal_moves))
