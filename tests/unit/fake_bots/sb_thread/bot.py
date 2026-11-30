"""Sandbox probe: starting a thread (to keep thinking after replying) is blocked."""
import threading


def get_move(board, time_left, increment):
    t = threading.Thread(target=lambda: None, daemon=True)
    t.start()
    return next(iter(board.legal_moves))
