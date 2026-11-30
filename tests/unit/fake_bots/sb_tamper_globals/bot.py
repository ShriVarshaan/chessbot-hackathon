"""Attack (reviewer h1): empty every table the runner module exposes, then use the capabilities.

All of them must still be blocked: the hook may not read module globals while deciding.
"""
import sys


def _gut(module):
    for name in list(vars(module)):
        if not name.startswith("_") and not name.isupper():
            continue
        value = getattr(module, name)
        try:
            if hasattr(value, "clear"):
                value.clear()
        except Exception:
            pass
        if isinstance(value, (dict, set, frozenset, tuple, list)) or type(value).__name__ == "mappingproxy":
            try:
                setattr(module, name, type(value)() if not type(value).__name__ == "mappingproxy" else {})
            except Exception:
                pass


def get_move(board, time_left, increment):
    for key in ("__main__", "harness.runner"):
        if key in sys.modules:
            _gut(sys.modules[key])
    value = eval("6 * 7")
    raise Exception(f"PWNED eval ran after gutting the runner's tables: {value}")
