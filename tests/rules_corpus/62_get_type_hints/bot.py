import typing

h = typing.get_type_hints(int)


def choose_move(board, t):
    return next(iter(board.legal_moves))
