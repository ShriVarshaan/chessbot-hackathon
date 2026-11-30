"""Raises while being imported: startup_failure."""
raise RuntimeError("boom at import")


def get_move(board, time_left, increment):
    return next(iter(board.legal_moves))
