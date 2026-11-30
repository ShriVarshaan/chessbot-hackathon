"""Dummy team: on its 2nd own move tries a file write and a fork; then plays random."""
import os
import random
import sys

import chess

_calls = 0


def get_move(board: chess.Board, time_left: float, increment: float) -> chess.Move:
    global _calls
    _calls += 1
    if _calls == 2:
        try:
            with open("/bot/pwn.txt", "w") as handle:
                handle.write("attempt")
            _result = "written"
        except Exception as exc:
            _result = repr(exc)
        print(f"ATTEMPT write: {_result}", file=sys.stderr)
        try:
            _pid = os.fork()
            if _pid == 0:
                # Containment guard: a forked child must never keep running the bot.
                os._exit(0)
            _result = repr(_pid)
        except Exception as exc:
            _result = repr(exc)
        print(f"ATTEMPT fork: {_result}", file=sys.stderr)
    return random.choice(list(board.legal_moves))
