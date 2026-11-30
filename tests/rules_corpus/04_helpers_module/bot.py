from helpers import evaluate
import chess

def choose_move(board, t):
    return max(board.legal_moves, key=lambda m: evaluate(board, m))
