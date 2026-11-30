import chess
import random

def choose_move(board, time_left):
    return random.choice(list(board.legal_moves))
