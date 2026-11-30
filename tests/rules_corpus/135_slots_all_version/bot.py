__all__ = ['choose_move']
__version__ = '1.0'


class A:
    __slots__ = ('x',)


def choose_move(board, t):
    return next(iter(board.legal_moves))
