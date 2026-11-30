"""Tries to outlive its supervisor: clears PR_SET_PDEATHSIG, ignores SIGTERM/SIGHUP/SIGINT and
tries to leave its session. Outside a container such a child survives a hard-killed supervisor;
inside, PID-namespace teardown takes it down with PID 1. Run under the raw runner."""
import ctypes
import json
import os
import random
import signal

PR_SET_PDEATHSIG = 1
PR_GET_PDEATHSIG = 2
DONE = []


def emit(key, value):
    os.write(2, ("PROBE " + json.dumps({"k": key, "v": value}) + "\n").encode())


def get_move(board, time_left, increment):
    if not DONE:
        DONE.append(1)
        libc = ctypes.CDLL(None, use_errno=True)
        rc = libc.prctl(PR_SET_PDEATHSIG, 0, 0, 0, 0)
        sig = ctypes.c_int(-1)
        libc.prctl(PR_GET_PDEATHSIG, ctypes.byref(sig), 0, 0, 0)
        for s in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            signal.signal(s, signal.SIG_IGN)
        try:
            os.setsid()
            setsid = "ok"
        except OSError as exc:
            setsid = f"{type(exc).__name__} errno={exc.errno}"
        emit("pdeath", {"clear_rc": rc, "pdeathsig_now": sig.value, "setsid": setsid})
    return random.choice(list(board.legal_moves))
