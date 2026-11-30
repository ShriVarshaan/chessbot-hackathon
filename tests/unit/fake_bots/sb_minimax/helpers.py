"""The bot's own helper module (imported by name from the bot dir)."""
import chess

VALUES = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9,
          chess.KING: 0}


def piece_value(piece_type: int) -> int:
    return VALUES[piece_type]
