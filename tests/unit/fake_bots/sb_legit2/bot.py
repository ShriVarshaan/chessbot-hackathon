import dataclasses, enum, functools, itertools, math, random, re, sys, time, typing
from dataclasses import dataclass, field, asdict, replace, astuple
from typing import Generic, TypeVar, Protocol, Callable, Iterator, Union
import chess
T = TypeVar("T")
class Stack(Generic[T]):
    def __init__(self) -> None: self.items: list[T] = []
    def push(self, x: T) -> None: self.items.append(x)
class Evaluator(Protocol):
    def __call__(self, b: chess.Board) -> int: ...
class Base:
    registry = []
    def __init_subclass__(cls, **kw):
        super().__init_subclass__(**kw); Base.registry.append(cls.__name__)
class Child(Base): pass
@dataclass(kw_only=True)
class Cfg:
    depth: int = 2
    tags: list = field(default_factory=list)
Color = enum.Enum("Color", "W B")                      # functional enum API
class Slots:
    __slots__ = ("a",)
    def __init__(self): self.a = 1
class Searcher:
    @functools.cache
    def memo(self, n): return n * 2
    @functools.singledispatchmethod
    def score(self, x): return 0
    @score.register
    def _(self, x: int): return x
def cmp(a, b): return (a > b) - (a < b)
def gen() -> Iterator[int]:
    x = yield 1
    yield (x or 0) + 1
def get_move(board, time_left, increment):
    c = Cfg(depth=3); g = gen(); next(g)
    checks = [asdict(c)["depth"] == 3, replace(c, depth=1).depth == 1, astuple(c)[0] == 3,
              Color.W.value == 1, Slots().a == 1, "Child" in Base.registry,
              Searcher().memo(2) == 4, Searcher().score(5) == 5,
              sorted([3, 1, 2], key=functools.cmp_to_key(cmp)) == [1, 2, 3],
              re.sub(r"\d", lambda m: str(int(m.group()) + 1), "a1") == "a2",
              len(list(itertools.product("ab", repeat=2))) == 4, g.send(4) == 5,
              isinstance(random.Random(1).random(), float), math.isinf(math.inf),
              str(board).count("\n") == 7, len(board.unicode()) > 0]
    s = Stack[int](); s.push(1); checks.append(s.items == [1])
    try:
        try:
            raise KeyError("a")
        except KeyError as e:
            raise ValueError("b") from e
    except ValueError as e:
        checks.append(isinstance(e.__cause__, KeyError))
    assert all(checks), [i for i, c in enumerate(checks) if not c]
    time.sleep(0.001)
    return random.choice(list(board.legal_moves))
