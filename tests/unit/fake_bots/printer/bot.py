"""Prints 10 MB per move (to stdout and stderr) before answering."""
import random
import sys

LINE = "x" * 999


def get_move(board, time_left, increment):
    for _ in range(5000):          # 5000 * 1000 B = 5 MB to stdout
        print(LINE)
    for _ in range(5000):          # and 5 MB to stderr
        print(LINE, file=sys.stderr)
    return random.choice(list(board.legal_moves))
