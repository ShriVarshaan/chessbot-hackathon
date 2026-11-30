from chess import syzygy


def choose_move(board, t):
    return next(iter(board.legal_moves))
