"""Baseline bot: negamax with alpha-beta on material only."""
import random
import time

import chess

VALUES = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5,
          chess.QUEEN: 9, chess.KING: 0}
MATE = 100000


class _Timeout(Exception):
    pass


def _evaluate(board: chess.Board) -> int:
    """Material from the side to move's point of view."""
    score = 0
    for piece_type, value in VALUES.items():
        score += value * (len(board.pieces(piece_type, board.turn))
                          - len(board.pieces(piece_type, not board.turn)))
    return score


def _order_key(board: chess.Board, move: chess.Move) -> int:
    if board.is_capture(move):
        victim = 1 if board.is_en_passant(move) else VALUES.get(
            board.piece_type_at(move.to_square), 0)
        attacker = VALUES[board.piece_type_at(move.from_square)]
        return 3000 + victim * 10 - attacker
    if move.promotion:
        return 2000 + VALUES[move.promotion]
    return 0


def _ordered(board: chess.Board):
    return sorted(board.legal_moves, key=lambda m: _order_key(board, m), reverse=True)


def _negamax(board, depth, alpha, beta, ply, deadline):
    if deadline is not None and time.perf_counter() > deadline:
        raise _Timeout
    if board.is_checkmate():
        return -(MATE - ply)
    if (board.is_stalemate() or board.is_insufficient_material()
            or board.is_fifty_moves() or board.is_repetition(3)):
        return 0
    if depth == 0:
        return _evaluate(board)
    best = -MATE - 1
    for move in _ordered(board):
        board.push(move)
        try:
            score = -_negamax(board, depth - 1, -beta, -alpha, ply + 1, deadline)
        finally:
            board.pop()
        if score > best:
            best = score
        if best > alpha:
            alpha = best
        if alpha >= beta:
            break
    return best


def _search_root(board, depth, deadline):
    """Return (best_score, [moves tied for best]). Scores every root move exactly."""
    best_score = -MATE - 1
    best_moves = []
    for move in _ordered(board):
        board.push(move)
        try:
            # Window just below best_score so ties are detected exactly.
            score = -_negamax(board, depth - 1, -MATE - 1, -(best_score - 1), 1, deadline)
        finally:
            board.pop()
        if score > best_score:
            best_score, best_moves = score, [move]
        elif score == best_score:
            best_moves.append(move)
    return best_score, best_moves


def get_move(board: chess.Board, time_left: float, increment: float) -> chess.Move:
    start = time.perf_counter()
    board = board.copy(stack=True)
    legal_count = board.legal_moves.count()
    _, moves = _search_root(board, 2, None)
    result = random.choice(moves)
    if time_left > 10 and legal_count <= 30:
        deadline = start + min(time_left / 20, 2.0)
        try:
            _, moves3 = _search_root(board, 3, deadline)
            result = random.choice(moves3)
        except _Timeout:
            pass
    return result
