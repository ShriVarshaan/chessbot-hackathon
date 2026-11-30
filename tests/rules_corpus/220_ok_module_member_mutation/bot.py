import collections
import random

Q = collections.deque()
Q.append(1)
random.shuffle([1, 2])
T = {}
T['a'] = 1


def choose_move(board, t):
    return next(iter(board.legal_moves))
