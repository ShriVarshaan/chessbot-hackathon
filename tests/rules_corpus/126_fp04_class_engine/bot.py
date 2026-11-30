import time
import math
import chess
from collections import defaultdict, OrderedDict

class Engine:
    """A tiny search engine."""
    def __init__(self):
        self.history = defaultdict(int)
        self.tt = OrderedDict()
        self.nodes = 0
        self.start = 0.0
    def __repr__(self):
        return f"Engine(nodes={self.nodes})"
    def search(self, board, depth):
        self.nodes += 1
        return 0
    def pick(self, board, budget):
        self.start = time.perf_counter()
        return max(board.legal_moves, key=lambda m: self.history[m.uci()])

ENGINE = Engine()

def get_move(board, time_left, increment):
    budget = time_left / 40 + increment
    return ENGINE.pick(board, math.floor(budget))

if __name__ == "__main__":
    b = chess.Board()
    print(get_move(b, 60.0, 0.0), ENGINE)
