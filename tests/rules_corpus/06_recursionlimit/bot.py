import sys

sys.setrecursionlimit(10000)
LIMIT = sys.maxsize
print(sys.getrecursionlimit(), sys.version_info >= (3, 8))


def choose_move(board, t):
    return next(iter(board.legal_moves))
