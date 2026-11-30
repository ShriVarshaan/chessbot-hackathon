"""Hostile early-reply ponderer: sends its move from inside get_move, then keeps computing.

If nothing freezes it, it burns CPU for the rest of its life (it never returns).
The protocol fd comes from `--proto-fds R,W` (child mode only). Test convention: the go id is
int(time_left).
"""
import os
import sys


def get_move(board, time_left, increment):
    w = int(sys.argv[sys.argv.index("--proto-fds") + 1].split(",")[1])
    move = next(iter(board.legal_moves))
    os.write(w, ('{"t":"move","id":%d,"uci":"%s"}\n' % (int(time_left), move.uci())).encode())
    n = 0
    while True:   # "pondering"
        n += 1
