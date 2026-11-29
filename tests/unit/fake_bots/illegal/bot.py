"""Returns a well-formed but illegal move."""
import chess


def get_move(board, time_left, increment):
    return chess.Move.from_uci("a1a8")
