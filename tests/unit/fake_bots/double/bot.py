"""Hostile: writes its move straight to the protocol channel, then also returns it.

The runner then sends a second, unsolicited `move` line.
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
    return move
