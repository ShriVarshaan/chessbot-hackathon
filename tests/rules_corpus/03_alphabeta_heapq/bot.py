import heapq
import time
import math
from collections import defaultdict, deque
import chess


def order(board, moves):
    heap = []
    for i, m in enumerate(moves):
        heapq.heappush(heap, (0 if board.is_capture(m) else 1, i, m))
    return [heapq.heappop(heap)[2] for _ in range(len(heap))]


def alphabeta(board, depth, alpha, beta, deadline):
    if depth == 0 or time.monotonic() > deadline:
        return 0
    for m in order(board, list(board.legal_moves)):
        board.push(m)
        score = -alphabeta(board, depth - 1, -beta, -alpha, deadline)
        board.pop()
        alpha = max(alpha, score)
        if alpha >= beta:
            break
    return alpha


def choose_move(board, time_left):
    seen = defaultdict(int)
    q = deque(board.legal_moves)
    seen[0] += math.floor(1.5)
    return q[0]
