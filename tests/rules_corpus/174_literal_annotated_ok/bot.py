from typing import Literal, Annotated


def f(a: Literal['a b', 1, True, b'x'], b: Annotated[int, 'some text here'], c: 'Literal["x y"]') -> tuple[int, ...]:
    return (1,)


def choose_move(board, t):
    return next(iter(board.legal_moves))
