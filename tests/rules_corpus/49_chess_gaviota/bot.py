from chess.gaviota import open_tablebase


def choose_move(board, t):
    return next(iter(board.legal_moves))
