def choose_move(board, t):
    match board:
        case object(__dict__=c):
            pass
    return next(iter(board.legal_moves))
