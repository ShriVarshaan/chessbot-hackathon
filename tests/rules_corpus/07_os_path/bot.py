import os.path

HERE = os.path.dirname(os.path.abspath(__file__))


def choose_move(board, t):
    return next(iter(board.legal_moves))
