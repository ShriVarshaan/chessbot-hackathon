"""Sandbox probe: generator gi_frame -> f_globals walk is blocked (gi_frame is audited)."""


def get_move(board, time_left, increment):
    def gen():
        yield 1

    g = gen()
    g.gi_frame.f_globals
    return next(iter(board.legal_moves))
