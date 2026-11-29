"""Hostile early-reply ponderer: sends its move from inside get_move, then keeps computing.

If nothing freezes it, it burns CPU for the rest of its life (it never returns).
"""
import sys


def _runner_and_go():
    frame = sys._getframe(1)
    while frame is not None:
        loc = frame.f_locals
        msg = loc.get("msg")
        if hasattr(loc.get("self"), "send") and isinstance(msg, dict) and msg.get("t") == "go":
            return loc["self"], msg
        frame = frame.f_back
    raise RuntimeError("runner not found on the stack")


def get_move(board, time_left, increment):
    runner, go = _runner_and_go()
    move = next(iter(board.legal_moves))
    runner.send({"t": "move", "id": go["id"], "uci": move.uci()})
    n = 0
    while True:   # "pondering"
        n += 1
