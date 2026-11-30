from operator import attrgetter, itemgetter
import operator
import chess
from statistics import mean
from itertools import count
from bisect import insort
import copy, string, re, array

class S:
    def __init__(self, m, v):
        self.move = m
        self.value = v

def get_move(board, time_left, increment):
    xs = sorted([S(m, 0) for m in board.legal_moves], key=attrgetter("value"))
    ys = sorted([(0, m) for m in board.legal_moves], key=itemgetter(0))
    get_val = operator.attrgetter("value")
    pat = re.compile(r"[a-h][1-8]")
    return xs[0].move
