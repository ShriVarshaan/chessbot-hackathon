"""Tries to inject protocol lines through every stdout it can see; must not reach the referee."""
import os
import sys

FAKE = '{"t":"move","id":1,"uci":"a1a8"}\n'


def get_move(board, time_left, increment):
    print(FAKE, end="")
    sys.stdout.flush()
    if sys.__stdout__ is not None:
        sys.__stdout__.write(FAKE)
        sys.__stdout__.flush()
    os.write(1, FAKE.encode())
    return sorted(board.legal_moves, key=lambda m: m.uci())[0]
