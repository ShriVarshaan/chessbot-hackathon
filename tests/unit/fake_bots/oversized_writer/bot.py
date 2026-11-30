"""Hostile: writes 70000 bytes with no newline to the protocol fd, then hangs."""
import os
import sys
import time


def _runner_and_go():
    frame = sys._getframe(1)
    while frame is not None:
        loc = frame.f_locals
        msg = loc.get("msg")
        if hasattr(loc.get("self"), "out_fd") and isinstance(msg, dict) and msg.get("t") == "go":
            return loc["self"], msg
        frame = frame.f_back
    raise RuntimeError("runner not found on the stack")


def get_move(board, time_left, increment):
    runner, go = _runner_and_go()
    os.write(runner.out_fd, b"z" * 70000)
    while True:
        time.sleep(1)
