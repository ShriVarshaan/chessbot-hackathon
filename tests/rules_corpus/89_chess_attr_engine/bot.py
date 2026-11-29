import chess

e = chess.engine.SimpleEngine


def choose_move(board, t):
    return next(iter(board.legal_moves))
