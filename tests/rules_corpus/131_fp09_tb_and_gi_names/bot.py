import chess

class Tables:
    def __init__(self):
        self.tb_hits = 0      # "tablebase hits"
        self.f_eval = 0.0     # final eval
        self.cr_count = 0     # castling-rights count
        self.ag_moves = []    # aggressive moves

def get_move(board, time_left, increment):
    t = Tables()
    t.tb_hits += 1
    return list(board.legal_moves)[0]
