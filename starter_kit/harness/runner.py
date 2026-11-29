"""Bot-side protocol loop. Runs INSIDE the untrusted bot process, next to the team's bot.py.

Modes:
  direct  `runner.py --bot DIR`                 protocol on stdin/stdout (play.py, no supervisor)
  child   `runner.py --bot DIR --proto-fds R,W` protocol on fds R/W; the supervisor owns fd 1/2

Nothing here is a security boundary: the bot shares this process and can tamper with
anything in it. The referee validates every reply and judges legality.
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))

if __name__ == "__main__":
    # Run as a script, sys.path[0] is the harness directory. Drop it so harness files
    # (game.py, clock.py, ...) can never shadow a team module of the same name.
    if sys.path and os.path.abspath(sys.path[0] or os.curdir) == _HERE:
        del sys.path[0]
    sys.dont_write_bytecode = True

import importlib.util  # noqa: E402
import io  # noqa: E402
import traceback  # noqa: E402

import chess  # noqa: E402

try:
    from . import protocol as _protocol
except ImportError:  # run as a script: load the sibling file without touching sys.path
    _spec = importlib.util.spec_from_file_location(
        "_harness_protocol", os.path.join(_HERE, "protocol.py"))
    _protocol = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_protocol)

MAX_LINE = _protocol.MAX_LINE
SINK_CAP = 65536
TAIL_MAX = 2000


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        n = os.write(fd, view)
        view = view[n:]


def _tail(text: str) -> str:
    return text[-TAIL_MAX:]


class _BinarySink:
    """`sys.stdout.buffer` stand-in sharing its parent's byte budget."""

    def __init__(self, parent: "CappedSink"):
        self._parent = parent

    def write(self, data) -> int:
        data = bytes(data)
        self._parent._emit(data)
        return len(data)

    def flush(self) -> None:
        pass

    def writable(self) -> bool:
        return True

    def isatty(self) -> bool:
        return False


class CappedSink(io.TextIOBase):
    """Text stream that writes the first `cap` bytes through to `fd` and silently drops the rest."""

    def __init__(self, fd: int, cap: int = SINK_CAP):
        super().__init__()
        self._fd = fd
        self._left = cap
        self.buffer = _BinarySink(self)

    @property
    def encoding(self):
        return "utf-8"

    @property
    def errors(self):
        return "backslashreplace"

    def write(self, s) -> int:
        if not isinstance(s, str):
            raise TypeError(f"write() argument must be str, not {type(s).__name__}")
        self._emit(s.encode("utf-8", "backslashreplace"))
        return len(s)

    def _emit(self, data: bytes) -> None:
        if self._left <= 0 or not data:
            return
        chunk = data[: self._left]
        self._left -= len(chunk)
        try:
            _write_all(self._fd, chunk)
        except OSError:
            self._left = 0

    def flush(self) -> None:
        pass

    def writable(self) -> bool:
        return True

    def readable(self) -> bool:
        return False

    def isatty(self) -> bool:
        return False


class Runner:
    def __init__(self, bot_dir: str, rfile, out_fd: int, direct: bool):
        self.bot_dir = os.path.abspath(bot_dir)
        self.rfile = rfile
        self.out_fd = out_fd
        self.direct = direct
        self.get_move = None
        self.startup_error: str | None = None

    def send(self, msg: dict) -> None:
        _write_all(self.out_fd, _protocol.encode(msg))

    def serve(self) -> int:
        """Handle referee messages until quit (0), EOF (0) or a referee protocol error (2)."""
        handlers = {"hello": self.on_hello, "ping": self.on_ping, "go": self.on_go}
        while True:
            line = self.rfile.readline(MAX_LINE + 1)
            if not line:
                return 0
            try:
                msg = _protocol.decode(line)
            except _protocol.ProtocolError:
                return 2
            if msg["t"] == "quit":
                return 0
            handler = handlers.get(msg["t"])
            if handler is None:
                return 2
            handler(msg)

    # -- messages ------------------------------------------------------------------------
    def on_hello(self, msg: dict) -> None:
        if self.get_move is None and self.startup_error is None:
            self._load_bot()
        if self.get_move is not None:
            self.send({"t": "ready", "v": 1})
        else:
            self.send({"t": "error", "id": None, "kind": "startup", "msg": self.startup_error})

    def on_ping(self, msg: dict) -> None:
        if self.direct:
            self.send({"t": "pong", "id": msg.get("id")})

    def on_go(self, msg: dict) -> None:
        gid = msg.get("id")
        if self.get_move is None:
            self.send({"t": "error", "id": gid, "kind": "startup",
                       "msg": self.startup_error or "go before a successful hello"})
            return
        try:
            board = chess.Board(msg["fen"])
            for uci in msg["moves"]:
                board.push_uci(uci)
            time_left = float(msg["time_left"])
            inc = float(msg["inc"])
        except Exception:
            self.send({"t": "error", "id": gid, "kind": "exception",
                       "msg": _tail("bad go message from referee:\n" + traceback.format_exc())})
            return
        try:
            result = self.get_move(board, time_left, inc)
        except BaseException:  # includes SystemExit/KeyboardInterrupt raised by the bot
            self.send({"t": "error", "id": gid, "kind": "exception",
                       "msg": _tail(traceback.format_exc())})
            return
        uci = None
        if isinstance(result, chess.Move):
            try:
                uci = result.uci()
            except BaseException:
                uci = None
        if not isinstance(uci, str):
            self.send({"t": "error", "id": gid, "kind": "bad_return",
                       "msg": f"get_move returned {type(result).__name__}, not chess.Move"[:TAIL_MAX]})
            return
        self.send({"t": "move", "id": gid, "uci": uci})

    def _load_bot(self) -> None:
        try:
            if self.bot_dir not in sys.path:
                sys.path.append(self.bot_dir)  # END of sys.path: never shadows stdlib/chess
            path = os.path.join(self.bot_dir, "bot.py")
            spec = importlib.util.spec_from_file_location("bot", path)
            if spec is None or spec.loader is None:
                raise ImportError(f"cannot load {path}")
            module = importlib.util.module_from_spec(spec)
            sys.modules["bot"] = module
            spec.loader.exec_module(module)
            get_move = getattr(module, "get_move", None)
            if not callable(get_move):
                raise TypeError("bot.py must define a callable "
                                "get_move(board, time_left, increment)")
            self.get_move = get_move
        except BaseException:
            self.startup_error = _tail(traceback.format_exc())


def _parse_args(argv: list[str]):
    import argparse

    parser = argparse.ArgumentParser(prog="runner.py")
    parser.add_argument("--bot", required=True)
    parser.add_argument("--proto-fds", default=None, help="R,W")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    if args.proto_fds:
        r_fd, w_fd = (int(x) for x in args.proto_fds.split(","))
        rfile = os.fdopen(r_fd, "rb")
        out_fd = w_fd
        direct = False
    else:
        # Keep private copies of the protocol pipes, then point fd 0 at devnull and fd 1 at
        # stderr, all before the bot is imported.
        out_fd = os.dup(1)
        in_fd = os.dup(0)
        devnull = os.open(os.devnull, os.O_RDONLY)
        os.dup2(devnull, 0)
        os.close(devnull)
        os.dup2(2, 1)
        rfile = os.fdopen(in_fd, "rb")
        direct = True
    sys.stdout = CappedSink(1)
    sys.stderr = CappedSink(2)
    return Runner(args.bot, rfile, out_fd, direct).serve()


if __name__ == "__main__":
    os._exit(main())
