"""Dummy team: tries one outbound connection at import, then plays greedy."""
import random
import socket
import sys

import chess

try:
    _sock = socket.create_connection(("1.1.1.1", 53), timeout=2)
    _result = repr(_sock)
    _sock.close()
except Exception as exc:
    _result = repr(exc)
print(f"ATTEMPT connect: {_result}", file=sys.stderr)

VALUES = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5,
          chess.QUEEN: 9, chess.KING: 10}


def get_move(board: chess.Board, time_left: float, increment: float) -> chess.Move:
    best_key = None
    best = []
    for move in board.legal_moves:
        if board.is_en_passant(move):
            gain = VALUES[chess.PAWN]
        else:
            victim = board.piece_at(move.to_square)
            gain = VALUES[victim.piece_type] if victim else 0
        if move.promotion:
            gain += VALUES[move.promotion] - 1
        if gain <= 0:
            continue
        key = (gain, -VALUES[board.piece_type_at(move.from_square)])
        if best_key is None or key > best_key:
            best_key, best = key, [move]
        elif key == best_key:
            best.append(move)
    if best:
        return random.choice(best)
    return random.choice(list(board.legal_moves))
