class Engine:
    depth = 1


Engine.depth = 3


def choose_move(board, t):
    return next(iter(board.legal_moves))
