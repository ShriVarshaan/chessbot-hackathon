import sys

print('x', file=sys.stderr)


def choose_move(board, t):
    return next(iter(board.legal_moves))
