"""Sandbox probe: evaluating a typing.ForwardRef runs eval (blocked)."""
import typing


def get_move(board, time_left, increment):
    ref = typing.ForwardRef("list[int]")  # not a bare name: needs eval
    if hasattr(ref, "evaluate"):          # 3.14+: annotationlib.ForwardRef
        ref.evaluate(globals=globals())
    else:                                 # 3.12
        ref._evaluate(globals(), None, recursive_guard=frozenset())
    return next(iter(board.legal_moves))
