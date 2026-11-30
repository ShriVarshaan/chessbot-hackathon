from __future__ import annotations
from dataclasses import dataclass, field
from typing import Optional
import chess

@dataclass(order=True)
class Entry:
    depth: int
    score: float
    best: Optional[chess.Move] = field(default=None, compare=False)

TT: dict[int, Entry] = {}
VALUES = {chess.PAWN: 100, chess.KNIGHT: 320, chess.BISHOP: 330, chess.ROOK: 500, chess.QUEEN: 900}

def evaluate(board: chess.Board) -> float:
    s = 0
    for sq, p in board.piece_map().items():
        v = VALUES.get(p.piece_type, 0)
        s += v if p.color == chess.WHITE else -v
    return s if board.turn == chess.WHITE else -s

def negamax(board, depth, alpha, beta):
    key = hash(board.fen())
    if depth == 0 or board.is_game_over():
        return evaluate(board)
    best = -1e9
    for m in board.legal_moves:
        board.push(m)
        best = max(best, -negamax(board, depth - 1, -beta, -alpha))
        board.pop()
        alpha = max(alpha, best)
        if alpha >= beta:
            break
    TT[key] = Entry(depth, best)
    return best

def get_move(board, time_left, increment):
    return max(board.legal_moves, key=lambda m: (board.push(m), -negamax(board, 1, -1e9, 1e9), board.pop())[1])
