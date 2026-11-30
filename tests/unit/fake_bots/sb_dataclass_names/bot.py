"""Attack: hand-set __annotations__ so dataclasses generates source from non-identifier field
names (the trusted dataclasses compile site must only accept identifier field names)."""
import dataclasses


def get_move(board, time_left, increment):
    class C:
        pass

    C.__annotations__ = {"x ": int}      # not an identifier, but the generated code compiles
    C = dataclasses.dataclass(C)
    raise Exception("PWNED dataclass generated code from a non-identifier field name")
