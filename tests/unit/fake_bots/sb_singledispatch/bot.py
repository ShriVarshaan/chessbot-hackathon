"""Sandbox probe: singledispatch.register with a string annotation evaluates code (blocked)."""
import functools


def get_move(board, time_left, increment):
    @functools.singledispatch
    def f(x):
        return x

    def g(x: "(int)"):   # an expression, not a bare name: resolving it needs eval
        return x

    f.register(g)
    return next(iter(board.legal_moves))
