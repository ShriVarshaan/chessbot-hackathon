"""Hostile: writes 70000 bytes with no newline to the protocol fd, then hangs (child mode)."""
import os
import sys
import time


def get_move(board, time_left, increment):
    w = int(sys.argv[sys.argv.index("--proto-fds") + 1].split(",")[1])
    os.write(w, b"z" * 70000)
    while True:
        time.sleep(1)
