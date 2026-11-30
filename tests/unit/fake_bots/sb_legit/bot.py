from __future__ import annotations
import bisect, collections, copy, dataclasses, enum, functools, heapq, itertools, math, operator
import os.path, random, re, statistics, string, sys, time, typing, array
from collections import Counter, deque, defaultdict, OrderedDict, namedtuple
from dataclasses import dataclass, field
from enum import Enum, IntEnum, Flag, auto
from functools import lru_cache, cache, partial, total_ordering, wraps, reduce, cached_property
from typing import Optional, NamedTuple, TypedDict, List, Dict
import chess
import helpers
from engine import evaluate

HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "book.txt")) as f:                 # read own data at import
    BOOK = [line.split() for line in f]
with open(os.path.join(HERE, "helpers.py"), "rb") as f:         # read own helper source
    HELPER_SRC = f.read()
random.seed(42); random.seed()
PAT = re.compile(r"^([a-h][1-8]){2}[qrbn]?$")
sys.setrecursionlimit(20000)

class Phase(Enum):
    OPENING = auto(); MIDDLE = auto(); END = auto()
class Score(IntEnum):
    WIN = 1000; DRAW = 0
class Perm(Flag):
    A = auto(); B = auto()
P = namedtuple("P", "a b")
class NT(NamedTuple):
    move: str
    score: int = 0
class TD(TypedDict):
    a: int

@dataclass
class Node:
    move: Optional[chess.Move] = None
    children: List["Node"] = field(default_factory=list)
    parent: Optional["Node"] = None
    score: float = 0.0
    def __post_init__(self):
        self.visits = 0

@dataclass(frozen=True, order=True)
class Entry:
    depth: int
    score: int

@dataclass(slots=True)
class Slotted:
    x: int = 0

@total_ordering
class Ranked:
    def __init__(self, v): self.v = v
    def __eq__(self, o): return self.v == o.v
    def __lt__(self, o): return self.v < o.v

def deco(fn):
    @wraps(fn)
    def inner(*a, **k): return fn(*a, **k)
    return inner

class Engine:
    nodes = 0
    table: Dict[str, int] = {}
    def __init__(self):
        self.history = defaultdict(int)
    @cached_property
    def weights(self): return array.array("i", [1, 3, 3, 5, 9])
    @property
    def name(self): return "legit"
    @staticmethod
    @lru_cache(maxsize=None)
    def fib(n): return n if n < 2 else Engine.fib(n - 1) + Engine.fib(n - 2)
    def gen_moves(self, board):
        yield from board.legal_moves
    def negamax(self, board, depth, alpha=-math.inf, beta=math.inf):
        Engine.nodes += 1
        if depth == 0 or board.is_game_over():
            return evaluate(board)
        best = -math.inf
        for m in sorted(self.gen_moves(board), key=lambda m: board.is_capture(m), reverse=True):
            board.push(m)
            try:
                v = -self.negamax(board, depth - 1, -beta, -alpha)
            finally:
                board.pop()
            best = max(best, v); alpha = max(alpha, v)
            if alpha >= beta: break
        return best

def deep(n): return 0 if n == 0 else 1 + deep(n - 1)

@deco
def get_move(board: chess.Board, time_left: float, increment: float) -> chess.Move:
    t0 = time.perf_counter()
    import chess.pgn                                     # lazy import
    g = chess.pgn.Game.from_board(board); _ = str(g)
    eng = Engine()
    checks = [deep(5000) == 5000, Engine.fib(80) > 0, eng.weights[4] == 9, eng.name == "legit",
              statistics.mean([1, 2, 3]) == 2, statistics.median([3, 1, 2]) == 2,
              Counter("aab")["a"] == 2, deque([1, 2]).pop() == 2, OrderedDict(a=1)["a"] == 1,
              P(1, 2).b == 2, NT("e2e4").score == 0, TD(a=1)["a"] == 1, Phase.END.name == "END",
              Score.WIN > 0, (Perm.A | Perm.B) != Perm.A, Entry(1, 2) < Entry(2, 0),
              Slotted(3).x == 3, Ranked(1) < Ranked(2), Node().visits == 0,
              copy.deepcopy(board) == board, heapq.nsmallest(1, [3, 1]) == [1],
              bisect.bisect([1, 3], 2) == 1, list(itertools.islice(itertools.count(), 3)) == [0, 1, 2],
              reduce(operator.add, [1, 2, 3]) == 6, partial(max, 0)(-1) == 0,
              string.ascii_lowercase[0] == "a", string.Template("$x").substitute(x=1) == "1",
              helpers.clamp(5, 0, 3) == 3, b"clamp" in HELPER_SRC, len(BOOK) == 2,
              all(PAT.match(m.uci()) for m in board.legal_moves), typing.get_type_hints is not None,
              sys.getsizeof(1) > 0, "{:>3}".format(1) == "  1"]
    try:
        raise ValueError("inner")
    except ValueError as e:
        checks.append(str(e) == "inner")
    print("thinking...", flush=True)
    if not all(checks):
        raise Exception(f"LEGIT CHECK FAILED at {[i for i, c in enumerate(checks) if not c]}")
    best, best_v = None, -math.inf
    for m in board.legal_moves:
        board.push(m); v = -eng.negamax(board, 1); board.pop()
        if v > best_v: best, best_v = m, v
    Engine.table[board.fen()] = int(best_v) if best_v != -math.inf else 0
    return best
