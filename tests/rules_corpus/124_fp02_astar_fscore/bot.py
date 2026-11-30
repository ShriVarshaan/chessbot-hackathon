import heapq
import chess

class Node:
    def __init__(self, board, g):
        self.board = board
        self.g_score = g
        self.f_score = g + 1
        self.f_value = 0
    def __lt__(self, other):
        return self.f_score < other.f_score

def get_move(board, time_left, increment):
    open_set = [Node(board.copy(), 0)]
    heapq.heapify(open_set)
    n = heapq.heappop(open_set)
    n.f_score += 1
    return next(iter(board.legal_moves))
