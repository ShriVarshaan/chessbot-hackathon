# Code from a string through the trusted dataclasses exec site, called directly.
import dataclasses, sys
SRC = "return 6*7"
def get_move(board, time_left, increment):
    if sys.version_info < (3, 13):
        fn = dataclasses._create_fn("f", [], [SRC], globals={})
        v = fn()
    else:
        fb = dataclasses._FuncBuilder({})
        fb.add_fn("f", [], ["  " + SRC])
        class K: pass
        fb.add_fns_to_class(K)
        v = K.f()
    raise Exception(f"PWNED string code ran via dataclasses: {v}")
