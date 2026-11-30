NAME = '__class__'


def choose_move(board, t):
    return next(iter(board.legal_moves))
