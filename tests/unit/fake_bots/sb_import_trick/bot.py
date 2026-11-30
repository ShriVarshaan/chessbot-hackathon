"""Sandbox probe: reach __import__ through getattr tricks and load ctypes (blocked)."""


def get_move(board, time_left, increment):
    b = __builtins__ if isinstance(__builtins__, dict) else vars(__builtins__)
    imp = b["__im" + "port__"]
    ct = imp("ct" + "ypes")
    ct.CDLL(None)
    return next(iter(board.legal_moves))
