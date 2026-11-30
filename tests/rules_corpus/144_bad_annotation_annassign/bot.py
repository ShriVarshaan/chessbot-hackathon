x: [i for i in range(3)] = 1


def choose_move(board, t):
    return next(iter(board.legal_moves))
