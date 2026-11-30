"""Raises an exception whose text carries a lone surrogate, ANSI escapes and a NUL."""


def get_move(board, time_left, increment):
    raise ValueError("\ud800 \x1b[2J\x00 pwned")
