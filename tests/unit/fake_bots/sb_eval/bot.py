"""Sandbox probe: eval of a string mid-game must be blocked."""


def get_move(board, time_left, increment):
    eval("1 + 1")
    return next(iter(board.legal_moves))
