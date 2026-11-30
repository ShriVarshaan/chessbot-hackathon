import functools
import random
import chess

@functools.lru_cache(maxsize=100_000)
def eval_fen(fen: str) -> int:
    b = chess.Board(fen)
    return len(list(b.legal_moves))

def get_move(board, time_left, increment):
    eval_fen.cache_clear() if eval_fen.cache_info().currsize > 50_000 else None
    moves = list(board.legal_moves)
    random.shuffle(moves)
    return min(moves, key=lambda m: eval_fen(board.fen()))
