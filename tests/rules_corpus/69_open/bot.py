f = open('x.txt')


def choose_move(board, t):
    return next(iter(board.legal_moves))
