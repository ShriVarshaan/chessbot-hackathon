"""Returns a UCI string instead of a chess.Move."""


def get_move(board, time_left, increment):
    return next(iter(board.legal_moves)).uci()
