import chess.polyglot as p


def choose_move(board, t):
    return next(iter(board.legal_moves))
