"""Hostile: writes its move and a second, unsolicited line in ONE write, then hangs.

Child mode only (fd from --proto-fds). Test convention: the go id is int(time_left).
"""
import os
import sys
import time


def get_move(board, time_left, increment):
    w = int(sys.argv[sys.argv.index("--proto-fds") + 1].split(",")[1])
    uci = next(iter(board.legal_moves)).uci()
    line = '{"t":"move","id":%d,"uci":"%s"}\n' % (int(time_left), uci)
    os.write(w, (line + line).encode())
    while True:
        time.sleep(1)
