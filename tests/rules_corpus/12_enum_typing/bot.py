from enum import Enum, auto
from typing import NamedTuple
import array
import bisect
import statistics
import copy
import itertools


class Phase(Enum):
    OPENING = auto()
    ENDGAME = auto()


class P(NamedTuple):
    x: int
    y: int


def choose_move(board, t):
    a = array.array('i', [1, 2, 3])
    i = bisect.bisect(a, 2)
    m = statistics.median([0, 1])
    b = copy.copy(board)
    return next(itertools.islice(b.legal_moves, 1))
