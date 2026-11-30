try:
    1 / 0
except Exception as e:
    fr = e.__traceback__.tb_frame


def choose_move(board, t):
    return next(iter(board.legal_moves))
