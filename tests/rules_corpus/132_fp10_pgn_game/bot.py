import chess
import chess.pgn

def get_move(board, time_left, increment):
    game = chess.pgn.Game.from_board(board)
    node = game.end()
    _ = chess.pgn.StringExporter(headers=False)
    return list(board.legal_moves)[0]
