import math
import random
import chess

VALUES = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 0}


def evaluate(board):
    score = 0
    for piece in board.piece_map().values():
        v = VALUES[piece.piece_type]
        score += v if piece.color == chess.WHITE else -v
    return score


def minimax(board, depth, maximizing):
    if depth == 0 or board.is_game_over():
        return evaluate(board)
    best = -math.inf if maximizing else math.inf
    for move in board.legal_moves:
        board.push(move)
        val = minimax(board, depth - 1, not maximizing)
        board.pop()
        best = max(best, val) if maximizing else min(best, val)
    return best


def choose_move(board, time_left):
    moves = list(board.legal_moves)
    random.shuffle(moves)
    return moves[0]
