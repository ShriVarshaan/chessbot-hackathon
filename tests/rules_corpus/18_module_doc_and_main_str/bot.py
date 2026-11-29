"""A bot with a plain docstring."""

NAME = "__main__"


def choose_move(board, t):
    return next(iter(board.legal_moves))
