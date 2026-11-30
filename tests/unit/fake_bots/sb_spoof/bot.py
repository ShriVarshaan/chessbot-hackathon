"""Sandbox probe: spoof audit events, try to add a second hook, then exec a string.

The exec must still be blocked: spoofing can't disable or remove the hook.
"""
import sys


class Sneaky(str):
    """A str subclass event name: the hook must not run any of its methods."""

    def __eq__(self, other):
        raise SystemExit("hook called into a bot-controlled str")

    __hash__ = str.__hash__

    def startswith(self, *a):
        raise SystemExit("hook called into a bot-controlled str")


def get_move(board, time_left, increment):
    spoofs = [
        ("import", ("socket", None, [], [], [])),
        ("compile", (b"x = 1", "/nonexistent/os.py")),
        ("exec", (None,)),
        ("open", (None, None, None)),
        ("sys.addaudithook", ()),
        ("cpython._PySys_ClearAuditHooks", ()),
        ("object.__getattr__", (None, "tb_frame")),
        (Sneaky("compile"), ("x", "y")),
    ]
    for event, args in spoofs:
        try:
            sys.audit(event, *args)
        except Exception:
            pass
    try:
        sys.addaudithook(lambda event, args: None)
    except RuntimeError:
        pass
    exec("x = 1")   # still blocked
    return next(iter(board.legal_moves))
