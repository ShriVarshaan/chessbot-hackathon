from dataclasses import dataclass, field
from functools import lru_cache
from typing import Optional, List, Dict, Tuple
import chess


@dataclass(order=True)
class Entry:
    depth: int
    move: Optional[chess.Move] = None
    extra: List[int] = field(default_factory=list)


@lru_cache(maxsize=4096)
def piece_count(fen: str) -> int:
    return len(chess.Board(fen).piece_map())


def choose_move(board: chess.Board, t: float) -> chess.Move:
    table: Dict[str, Tuple[int, int]] = {}
    table[board.fen()] = (piece_count(board.fen()), 0)
    return next(iter(board.legal_moves))
