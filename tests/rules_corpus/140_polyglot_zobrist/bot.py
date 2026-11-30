import chess
import chess.polyglot

h = chess.polyglot.zobrist_hash(chess.Board())


def choose_move(board, t):
    return next(iter(board.legal_moves))
