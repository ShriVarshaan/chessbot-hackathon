"""Sandbox probe: importing socket at module level is blocked -> startup failure."""
import socket  # noqa: F401


def get_move(board, time_left, increment):  # pragma: no cover
    return next(iter(board.legal_moves))
