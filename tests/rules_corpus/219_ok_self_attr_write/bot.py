class Engine:
    def __init__(self):
        self.x = 1
        self.x += 2
        del self.x


def choose_move(board, t):
    return next(iter(board.legal_moves))
