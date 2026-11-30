import math

def evaluate(board, move):
    return math.sqrt(1) + (1 if board.is_capture(move) else 0)
