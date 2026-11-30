from typing import Optional, List
import chess


def f(x: 'Optional[chess.Move]', y: 'List[int]' = None, *a: int, **k: 'dict[str, int]') -> 'list[int] | None':
    z: 'int' = 0
    return None


def choose_move(board, t):
    return next(iter(board.legal_moves))
