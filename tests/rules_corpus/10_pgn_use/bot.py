import chess.pgn
from chess import pgn

TEXT = '1. e4 e5 *'


def choose_move(board, t):
    return next(iter(board.legal_moves))
