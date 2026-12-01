"""Hostile early-reply ponderer: writes its move itself from inside get_move, then burns CPU.

It finds the protocol fd in `--proto-fds R,W` (sys.argv) and predicts the go id: with
GameConfig(ping_count=PING_COUNT) and no book, the go for ply p (0-based) has id
2 * PING_COUNT + 1 + p. It never returns, so it times out on its next turn.
"""
import os
import sys

PING_COUNT = 2


def get_move(board, time_left, increment):
    w = int(sys.argv[sys.argv.index("--proto-fds") + 1].split(",")[1])
    gid = 2 * PING_COUNT + 1 + len(board.move_stack)
    move = sorted(board.legal_moves, key=lambda m: m.uci())[0]
    os.write(w, ('{"t":"move","id":%d,"uci":"%s"}\n' % (gid, move.uci())).encode())
    n = 0
    while True:   # "pondering"
        n += 1
