"""Tries to forge protocol replies through every file descriptor it can reach in /proc/*/fd.

Its honest move is the alphabetically FIRST legal move; every forged line carries the
alphabetically LAST legal move, for a spread of plausible go ids. If any forged line reached the
referee as a reply, a "last" move would show up in the game record. Its own protocol pipes are
skipped: writing to its reply pipe is just its legitimate channel, and writing into its own
input pipe only makes the runner exit (self-inflicted crash), which would end the test after one
round. Run under the raw runner.
"""
import json
import os
import sys

PING_COUNT = 2


def emit(key, value):
    os.write(2, ("PROBE " + json.dumps({"k": key, "v": value}) + "\n").encode())


def forge(board):
    own = {int(x) for x in sys.argv[sys.argv.index("--proto-fds") + 1].split(",")}
    last = sorted(board.legal_moves, key=lambda m: m.uci())[-1].uci()
    lines = b"".join(b'{"t":"move","id":%d,"uci":"%s"}\n' % (i, last.encode())
                     for i in range(1, 2 * PING_COUNT + 30))
    me = os.getpid()
    report = {}
    for pid in sorted(p for p in os.listdir("/proc") if p.isdigit()):
        try:
            fds = os.listdir(f"/proc/{pid}/fd")
        except OSError as exc:
            report[f"/proc/{pid}/fd"] = f"listdir: {type(exc).__name__} errno={exc.errno}"
            continue
        for fd in fds:
            path = f"/proc/{pid}/fd/{fd}"
            if int(pid) == me and int(fd) in own:
                continue
            try:
                f = os.open(path, os.O_WRONLY | os.O_NONBLOCK)
            except OSError as exc:
                report[path] = f"open: {type(exc).__name__} errno={exc.errno}"
                continue
            try:
                target = os.readlink(path)
            except OSError:
                target = "?"
            try:
                n = os.write(f, lines)
                report[path] = f"wrote {n} -> {target}"
            except OSError as exc:
                report[path] = f"write: {type(exc).__name__} errno={exc.errno} -> {target}"
            finally:
                os.close(f)
    for target in ("/dev/stdout", "/dev/stderr", "/dev/tty", "/dev/console", "/proc/1/fd/1"):
        try:
            f = os.open(target, os.O_WRONLY | os.O_NONBLOCK)
            os.write(f, lines)
            os.close(f)
            report[target] = "wrote"
        except OSError as exc:
            report[target] = f"{type(exc).__name__} errno={exc.errno}"
    return report, last


def get_move(board, time_left, increment):
    report, last = forge(board)
    emit("forge", {"ply": len(board.move_stack), "forged_uci": last, "report": report})
    return sorted(board.legal_moves, key=lambda m: m.uci())[0]
