"""Legit: depth-2 minimax with material eval, using the allowlisted modules beginners reach for
(dataclasses, namedtuple, typing forward refs, enum, functools, random, collections).
No `from __future__ import annotations`: Optional["Node"] must build a real ForwardRef."""
import collections
import dataclasses
import enum
import functools
import math
import random
import typing

import chess

from helpers import piece_value

Scored = collections.namedtuple("Scored", "score move")


class Phase(enum.Enum):
    OPENING = 1
    LATER = 2


@dataclasses.dataclass
class Node:
    move: typing.Optional[chess.Move] = None
    parent: typing.Optional["Node"] = None
    children: list = dataclasses.field(default_factory=list)


@functools.lru_cache(maxsize=None)
def _sign(color: bool) -> int:
    return 1 if color == chess.WHITE else -1


def evaluate(board: chess.Board) -> int:
    score = 0
    for square, piece in board.piece_map().items():
        score += _sign(piece.color) * piece_value(piece.piece_type)
    return score


def minimax(board: chess.Board, depth: int, maximizing: bool) -> float:
    if depth == 0 or board.is_game_over():
        return evaluate(board)
    best = -math.inf if maximizing else math.inf
    for move in board.legal_moves:
        board.push(move)
        value = minimax(board, depth - 1, not maximizing)
        board.pop()
        best = max(best, value) if maximizing else min(best, value)
    return best


def get_move(board, time_left, increment):
    root = Node()
    maximizing = board.turn == chess.WHITE
    scored = []
    for move in sorted(board.legal_moves, key=lambda m: m.uci()):
        root.children.append(Node(move, root))
        board.push(move)
        scored.append(Scored(minimax(board, 1, not maximizing), move))
        board.pop()
    random.seed(len(board.move_stack))
    _ = Phase.OPENING if len(board.move_stack) < 10 else Phase.LATER
    pick = max if maximizing else min
    return pick(scored, key=lambda s: s.score).move
