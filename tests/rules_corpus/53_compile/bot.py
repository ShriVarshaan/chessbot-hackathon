c = compile('1', 's', 'eval')


def choose_move(board, t):
    return next(iter(board.legal_moves))
