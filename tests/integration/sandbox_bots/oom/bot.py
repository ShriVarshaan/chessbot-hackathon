"""Allocates (and touches) 1 GB on its first move; the 512 MB cgroup OOM-kills it."""
import random

HOARD = []


def get_move(board, time_left, increment):
    HOARD.append(bytearray(b"\x01") * (1 << 30))
    return random.choice(list(board.legal_moves))
