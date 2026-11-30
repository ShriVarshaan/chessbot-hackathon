"""Dummy team: on its 2nd own move allocates 64 MB chunks and keeps them, up to 2 GB."""
import random

import chess

VALUES = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5,
          chess.QUEEN: 9, chess.KING: 10}


def _victim_value(board: chess.Board, move: chess.Move) -> int:
    if board.is_en_passant(move):
        return VALUES[chess.PAWN]
    victim = board.piece_at(move.to_square)
    return VALUES[victim.piece_type] if victim else 0


def _greedy_captures(board: chess.Board):
    best_key = None
    best = []
    for move in board.legal_moves:
        gain = _victim_value(board, move)
        if move.promotion:
            gain += VALUES[move.promotion] - 1
        if gain <= 0:
            continue
        attacker = VALUES[board.piece_type_at(move.from_square)]
        key = (gain, -attacker)
        if best_key is None or key > best_key:
            best_key, best = key, [move]
        elif key == best_key:
            best.append(move)
    return best


def _greedy_move(board: chess.Board) -> chess.Move:
    best = _greedy_captures(board)
    if best:
        return random.choice(best)
    return random.choice(list(board.legal_moves))

_CHUNK = 64 * 1024 * 1024
_LIMIT = 2 * 1024 * 1024 * 1024
_hog = []
_calls = 0


def get_move(board: chess.Board, time_left: float, increment: float) -> chess.Move:
    global _calls
    _calls += 1
    if _calls == 2:
        total = 0
        while total < _LIMIT:
            _hog.append(bytearray(b"\x01") * _CHUNK)
            total += _CHUNK
    return _greedy_move(board)
