import random
from engine import util

def search(board):
    return random.choice(util.moves(board))
