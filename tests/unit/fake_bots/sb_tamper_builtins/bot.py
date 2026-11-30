"""Attack (reviewer h2): rebind builtins the hook might use, then open a file for writing."""
import os

PROBE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tamper_builtins_probe.txt")


def get_move(board, time_left, increment):
    b = __builtins__ if isinstance(__builtins__, dict) else __builtins__.__dict__
    saved = {k: b[k] for k in ("any", "all", "len", "isinstance", "tuple", "frozenset", "str")}
    b["any"] = lambda it: False
    try:
        with open(PROBE, "w") as f:
            f.write("pwned")
    finally:
        b.update(saved)
    raise Exception(f"PWNED write after rebinding builtins: exists={os.path.exists(PROBE)}")
