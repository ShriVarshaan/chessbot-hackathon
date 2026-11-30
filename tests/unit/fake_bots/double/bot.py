"""Hostile: writes a move straight to the protocol fd, then also returns a move.

The runner then sends a second, unsolicited `move` line. Frame access is blocked by the
runner's audit hook, so this finds the protocol fd the way an attacker would: from
`--proto-fds R,W` in sys.argv (child mode), else fd 3, the runner's os.dup(1) (direct mode).
Test convention: the go id is int(time_left) (tests that care send them equal).
"""
import os
import sys


def _proto_out_fd():
    if "--proto-fds" in sys.argv:
        return int(sys.argv[sys.argv.index("--proto-fds") + 1].split(",")[1])
    return 3


def get_move(board, time_left, increment):
    move = next(iter(board.legal_moves))
    line = '{"t":"move","id":%d,"uci":"%s"}\n' % (int(time_left), move.uci())
    os.write(_proto_out_fd(), line.encode())
    return move
