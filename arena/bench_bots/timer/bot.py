"""Timing probe bot (T07b, T15): fixed CPU work per move, reports its own timings on stderr.

Each move it runs WORK iterations of a pure-Python loop, picks a random legal move, and prints
`BENCH <ply> <get_move_s> <work_s>` to stderr (the harness keeps the first 64 KB). The referee's
elapsed time minus get_move_s is the referee-vs-bot overhead; work_s compared across slots is
the CPU-speed spread.
"""
import random
import sys
import time

WORK = 150_000


def get_move(board, time_left, increment):
    t0 = time.perf_counter()
    acc = 0
    for i in range(WORK):
        acc = (acc * 31 + i) & 0xFFFF
    t1 = time.perf_counter()
    move = random.choice(list(board.legal_moves))
    t2 = time.perf_counter()
    print(f"BENCH {len(board.move_stack)} {t2 - t0:.6f} {t1 - t0:.6f}", file=sys.stderr)
    return move
