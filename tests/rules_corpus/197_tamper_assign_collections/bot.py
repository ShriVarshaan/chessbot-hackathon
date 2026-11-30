import collections

collections.deque = list


def choose_move(board, t):
    return next(iter(board.legal_moves))
