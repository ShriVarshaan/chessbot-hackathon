def choose_move(board, t):
    match board:
        case object(f_back=b):
            pass
    return next(iter(board.legal_moves))
