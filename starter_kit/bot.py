"""Your chess bot. Start here.

The referee calls get_move() every time it is your turn. You must return a
legal move. If you return an illegal move, crash, or run out of time, you lose.

Rules of the road
-----------------
* Time control: 30 seconds on your clock, plus 0.5 seconds added after every
  move you make. If your clock reaches zero you lose, so keep at least 0.2 s
  in reserve and never think for longer than you can afford.
* print() is fine. Output goes to a log file and cannot break anything.
* Only a few imports are allowed (chess, random, time, math, plus the standard
  library pieces listed in the README). Network, files, subprocesses and other
  tricks are banned. See the README for the full list.
"""
import random

import chess


def get_move(board: chess.Board, time_left: float, increment: float) -> chess.Move:
    """Choose a move.

    board      The current position, a python-chess Board. It is your turn.
               You may change it freely (push moves, pop them) while thinking.
    time_left  Seconds left on YOUR clock right now.
    increment  Seconds added to your clock after each move you complete.

    Return a chess.Move. Moves in board.legal_moves are always legal, and they
    already carry the promotion piece (for example e7e8q) when a pawn promotes.
    """
    # List every legal move. board.legal_moves is iterable; list() makes it a list.
    legal_moves = list(board.legal_moves)

    # --- Idea to extend: a simple one-ply evaluation -----------------------
    # Try each move, score the resulting position, keep the best one.
    #
    # PIECE_VALUES = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3,
    #                 chess.ROOK: 5, chess.QUEEN: 9}
    #
    # def material(b, color):
    #     total = 0
    #     for piece_type, value in PIECE_VALUES.items():
    #         total += value * len(b.pieces(piece_type, color))
    #     return total
    #
    # me = board.turn
    # best_move, best_score = None, -10**9
    # for move in legal_moves:
    #     board.push(move)                  # play the move...
    #     score = material(board, me) - material(board, not me)
    #     board.pop()                       # ...and take it back
    #     if score > best_score:
    #         best_move, best_score = move, score
    # return best_move
    # -----------------------------------------------------------------------

    # For now: play a random legal move.
    return random.choice(legal_moves)
