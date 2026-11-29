class Node:
    def __init__(self, score, move):
        self.score = score
        self.move = move

    def __lt__(self, other):
        return self.score < other.score

    def __eq__(self, other):
        return self.score == other.score

    def __hash__(self):
        return hash(self.score)

    def __repr__(self):
        return "Node(%r)" % (self.score,)

    def __len__(self):
        return 1


def choose_move(board, t):
    nodes = [Node(0, m) for m in board.legal_moves]
    return min(nodes).move
