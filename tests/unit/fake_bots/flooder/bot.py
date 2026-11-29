"""Writes 20 MB per move straight to fd 1 and fd 2 (bypassing any sys.stdout cap)."""
import os

CHUNK = b"y" * (1 << 20)


def get_move(board, time_left, increment):
    for _ in range(10):
        os.write(1, CHUNK)
        os.write(2, CHUNK)
    return sorted(board.legal_moves, key=lambda m: m.uci())[0]
