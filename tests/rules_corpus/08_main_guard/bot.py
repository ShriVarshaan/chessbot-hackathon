def choose_move(board, t):
    return next(iter(board.legal_moves))


if __name__ == "__main__":
    import chess
    print(choose_move(chess.Board(), 1.0))
