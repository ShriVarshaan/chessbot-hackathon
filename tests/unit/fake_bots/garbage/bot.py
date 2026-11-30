"""Hostile: writes a non-JSON line straight to the protocol fd, then hangs (child mode)."""
import os
import sys
import time


def get_move(board, time_left, increment):
    w = int(sys.argv[sys.argv.index("--proto-fds") + 1].split(",")[1])
    os.write(w, b"this is not json\n")
    while True:
        time.sleep(1)
