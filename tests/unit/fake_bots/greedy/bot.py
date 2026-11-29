"""Deterministic: captures the most valuable piece it can, else the first legal move by UCI."""
import chess

VALUE = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9}


def get_move(board, time_left, increment):
    best, best_score = None, -1
    for move in sorted(board.legal_moves, key=lambda m: m.uci()):
        victim = board.piece_type_at(move.to_square)
        score = VALUE.get(victim, 0) if victim else 0
        if score > best_score:
            best, best_score = move, score
    return best
