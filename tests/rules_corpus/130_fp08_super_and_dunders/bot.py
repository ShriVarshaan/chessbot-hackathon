import chess

class Base:
    def __init__(self, depth=3):
        self.depth = depth

class Deep(Base):
    def __init__(self):
        super().__init__(depth=5)
        self.__cache = {}          # name-mangled private attribute
    def score(self):
        return self.__cache.get(1, 0)

def get_move(board, time_left, increment):
    d = Deep()
    print(type(d).__name__, d.__class__.__name__, d.__doc__)
    return list(board.legal_moves)[0]
