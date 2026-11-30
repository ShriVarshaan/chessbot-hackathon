import typing

f = typing.evaluate_forward_ref


def choose_move(board, t):
    return next(iter(board.legal_moves))
