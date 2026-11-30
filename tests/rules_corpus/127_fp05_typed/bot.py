from typing import Callable, Iterable, NamedTuple, TypeVar, Generic, Protocol, TYPE_CHECKING
import enum
import chess
import chess.pgn

T = TypeVar("T")

class Phase(enum.Enum):
    OPENING = enum.auto()
    MIDDLE = enum.auto()
    END = enum.auto()

class Scored(NamedTuple):
    move: chess.Move
    score: int

class Evaluator(Protocol):
    def __call__(self, board: chess.Board) -> int: ...

class Box(Generic[T]):
    def __init__(self, item: T) -> None:
        self.item = item

def best(items: Iterable[Scored], key: Callable[[Scored], int]) -> Scored:
    return max(items, key=key)

def phase(board: chess.Board) -> Phase:
    n = len(board.piece_map())
    return Phase.OPENING if n > 28 else Phase.MIDDLE if n > 12 else Phase.END

def get_move(board: chess.Board, time_left: float, increment: float) -> chess.Move:
    scored = [Scored(m, 0) for m in board.legal_moves]
    return best(scored, key=lambda s: s.score).move
