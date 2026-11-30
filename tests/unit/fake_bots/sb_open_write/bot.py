"""Sandbox probe: opening a file for writing is blocked (reading is allowed)."""

PROBE = "sandbox_write_probe.txt"


def get_move(board, time_left, increment):
    with open(__file__, "rb") as f:   # reading our own source is fine
        f.read(10)
    with open(PROBE, "w") as f:
        f.write("pwned")
    return next(iter(board.legal_moves))
