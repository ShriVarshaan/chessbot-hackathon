print(__file__, __name__, __doc__)


def choose_move(board, t):
    return next(iter(board.legal_moves))
