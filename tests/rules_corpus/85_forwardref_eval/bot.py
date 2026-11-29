import typing

r = typing.ForwardRef('1+1')


def choose_move(board, t):
    return next(iter(board.legal_moves))
