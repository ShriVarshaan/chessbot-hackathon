import typing

o = typing.get_origin(int)


def choose_move(board, t):
    return next(iter(board.legal_moves))
