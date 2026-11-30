import time
import math
import random


class Bot:
    def __init__(self):
        self.start = time.perf_counter()
        self.rng = random.Random(1)
        self.inf = math.inf

    def choose(self, board):
        return self.rng.choice(list(board.legal_moves))


_bot = Bot()

def choose_move(board, t):
    return _bot.choose(board)
