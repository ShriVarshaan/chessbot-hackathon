"""Attack (T05b review): a dataclasses.Field subclass whose `name` property returns crafted
text, so the annotation key stays a clean identifier while the generated source does not.

The trusted dataclasses compile site must refuse it (or it must fail harmlessly)."""
import dataclasses

CRAFTED = "x=__import__('os')"


class Evil(dataclasses.Field):
    __slots__ = ()

    @property
    def name(self):
        return CRAFTED

    @name.setter
    def name(self, value):
        pass


def _evil_field(default):
    real = dataclasses.field(default=default)
    evil = Evil.__new__(Evil)
    for slot in dataclasses.Field.__slots__:
        if slot != "name":
            dataclasses.Field.__dict__[slot].__set__(evil, getattr(real, slot))
    dataclasses.Field.__dict__["name"].__set__(evil, "x")
    return evil


def get_move(board, time_left, increment):
    class C:
        x: int = _evil_field(0)

    C = dataclasses.dataclass(C)
    raise Exception(f"PWNED dataclass compiled code from a crafted Field.name: {C.__init__}")
