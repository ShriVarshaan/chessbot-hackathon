from __future__ import annotations

try:
    import chess.pgn
except ImportError:
    chess = None

import re
import string

PAT = re.compile(r'e[2-4]')
LETTERS = string.ascii_lowercase


def choose_move(board, t):
    return next(iter(board.legal_moves))
