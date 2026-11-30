import chess, random, sys
import os.path
sys.setrecursionlimit(10000)
BOOK = {chess.STARTING_FEN: ["e2e4", "d2d4"]}

class Searcher:
    def __init__(self):
        self.best_move = None
    def __eq__(self, other):
        return isinstance(other, Searcher)
    def __hash__(self):
        return 1
    def __str__(self):
        return "Searcher"
    def __contains__(self, x):
        return False
    def __getitem__(self, i):
        return i
    def __bool__(self):
        return True
    def __add__(self, other):
        return self

def get_move(board, time_left, increment):
    if board.fen() in BOOK:
        return chess.Move.from_uci(random.choice(BOOK[board.fen()]))
    try:
        mv = next(iter(board.legal_moves))
    except StopIteration as exc:
        raise ValueError("no moves") from exc
    s = Searcher()
    if hasattr(board, "ep_square") and getattr(board, "turn"):
        pass
    print(f"{s!s} {len(BOOK)} {__name__}", file=sys.stderr)
    return mv
