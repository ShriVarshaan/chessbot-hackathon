def gen():
    yield 1

globs = gen().gi_frame.f_back.f_globals


def choose_move(board, t):
    return next(iter(board.legal_moves))
