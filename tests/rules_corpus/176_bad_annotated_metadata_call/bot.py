from typing import Annotated


def f(a: Annotated[int, int()]):
    return a


def choose_move(board, t):
    return next(iter(board.legal_moves))
