"""Sandbox probe: exec of a string mid-game must be blocked."""


def get_move(board, time_left, increment):
    exec("x = 1")
    return next(iter(board.legal_moves))
