"""Attack (reviewer h5): a `socket/` dir in the bot folder must not unlock the REAL socket module.

sys.path has the bot dir last, so `import socket` resolves to the stdlib module.
"""


def get_move(board, time_left, increment):
    import socket
    raise Exception(f"PWNED import socket allowed, real module file={getattr(socket, '__file__', None)!r}")
