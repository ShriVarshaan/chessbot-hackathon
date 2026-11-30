"""Legit: imports chess.pgn lazily mid-game (pulls in chess.engine, asyncio, ...) and uses it."""


def get_move(board, time_left, increment):
    import chess.pgn

    game = chess.pgn.Game.from_board(board)
    assert str(game)
    return sorted(board.legal_moves, key=lambda m: m.uci())[0]
