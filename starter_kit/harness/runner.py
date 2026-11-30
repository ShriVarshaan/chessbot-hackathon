"""Bot-side protocol loop. Runs INSIDE the untrusted bot process, next to the team's bot.py.

Modes:
  direct  `runner.py --bot DIR`                 protocol on stdin/stdout (play.py, no supervisor)
  child   `runner.py --bot DIR --proto-fds R,W` protocol on fds R/W; the supervisor owns fd 1/2

Nothing here is the security boundary: the bot shares this process. The referee validates
every reply and judges legality; the container confines the process. Right before the bot is
imported, a runtime audit hook (install_audit_hook) is installed as a second layer behind the
static checker.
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
import linecache  # noqa: E402
from types import TracebackType as _TracebackType  # noqa: E402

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


# ---------------------------------------------------------------------------------------------
# Runtime audit hook (PEP 578): a second layer behind the static checker (harness/rules.py).
#
# Installed right before bot.py is imported; CPython offers no way to remove it. It is NOT the
# security boundary (the container is), but it stops whole classes of tricks that a static
# checker can't see: code from strings, frame walking, process/thread/socket creation,
# writes, ctypes. A blocked event raises RuntimeError("blocked by arena sandbox: <event>").
#
# The hook is a closure over immutable, precomputed data plus one re-entrancy flag. Nothing
# reachable from module globals references it; frames and gc (the ways to reach it) are
# blocked for bot code.
# ---------------------------------------------------------------------------------------------

# TODO(T05): import this from harness/rules.py once it is merged, so both layers share one list.
BOT_IMPORT_ALLOWLIST = frozenset({
    "chess", "chess.pgn", "math", "random", "time", "itertools", "functools", "collections",
    "heapq", "bisect", "dataclasses", "enum", "array", "copy", "statistics", "string", "re",
    "typing", "operator", "sys", "os.path", "__future__",
})
# Allowlisted names whose submodules are allowed too (T05: "the module or any submodule",
# except chess -> only chess.pgn, and os.path exactly).
_SUBMODULES_TOO = BOT_IMPORT_ALLOWLIST - {"chess", "chess.pgn", "sys", "os.path"}

SANDBOX_BLOCKED = "blocked by arena sandbox"

_ALWAYS_BLOCKED = frozenset({
    "os.system", "os.exec", "os.spawn", "os.posix_spawn", "os.fork", "os.forkpty",
    "os.kill", "os.killpg", "signal.pthread_kill", "os.startfile", "os.add_dll_directory",
    "subprocess.Popen", "_thread.start_new_thread", "_thread.start_joinable_thread",
    "mmap.__new__",
    "sys.settrace", "sys.setprofile", "sys.addaudithook", "sys._current_frames",
    "sys._current_exceptions", "sys.monitoring.register_callback", "sys.remote_exec",
    "pickle.find_class",
    "builtins.input", "builtins.breakpoint",
    "gc.get_objects", "gc.get_referrers", "gc.get_referents",
    "resource.setrlimit", "resource.prlimit",
    # filesystem mutation (writes through open() are handled by the "open" rule)
    "os.remove", "os.rename", "os.rmdir", "os.mkdir", "os.symlink", "os.link", "os.truncate",
    "os.chmod", "os.chown", "os.utime", "os.chflags", "os.lchflags", "os.setxattr",
    "os.removexattr",
})
_BLOCKED_PREFIXES = (
    "ctypes.", "socket.", "_winapi.", "winreg.", "shutil.", "tempfile.", "urllib.", "http.",
    "ftplib.", "smtplib.", "poplib.", "imaplib.", "nntplib.", "telnetlib.", "webbrowser.",
    "sqlite3.", "os.exec", "os.spawn", "os.posix_spawn",
)
# Events that need a decision (everything else passes untouched, which keeps the hook cheap).
_R_IMPORT, _R_COMPILE, _R_EXEC, _R_OPEN, _R_FRAME, _R_GETATTR, _R_SETATTR, _R_MARSHAL = range(8)
_RULES = {
    "import": _R_IMPORT, "compile": _R_COMPILE, "exec": _R_EXEC, "open": _R_OPEN,
    "sys._getframe": _R_FRAME, "object.__getattr__": _R_GETATTR,
    "object.__setattr__": _R_SETATTR, "object.__delattr__": _R_SETATTR,
    "marshal.loads": _R_MARSHAL, "marshal.load": _R_MARSHAL,
    # code.replace()/types.FunctionType: the stdlib uses them (types.coroutine, annotationlib)
    "code.__new__": _R_SETATTR, "function.__new__": _R_SETATTR,
}
# Audited attributes that hand out frames: only the runner's own traceback formatting may read
# them. Every other audited attribute (__code__, __defaults__, gi_code, ...) is fine for library
# code (inspect, annotationlib, dataclasses) but not for bot code.
_FRAME_ATTRS = frozenset({"tb_frame", "gi_frame", "cr_frame", "ag_frame", "f_back", "f_code"})
# Events the hook itself raises while deciding (frame lookups, reading a source file).
_NESTED_OK = frozenset({"sys._getframe", "object.__getattr__", "open"})

_BOT, _RUNNER, _HARNESS, _LIB, _OTHER = range(5)


def _lib_roots() -> tuple:
    import site
    import sysconfig

    paths = sysconfig.get_paths()
    roots = [paths.get(k) for k in ("stdlib", "platstdlib", "purelib", "platlib")]
    try:
        roots += site.getsitepackages()
    except AttributeError:
        pass
    try:
        roots.append(site.getusersitepackages())
    except AttributeError:
        pass
    roots.append(os.path.dirname(os.path.dirname(os.path.abspath(chess.__file__))))
    roots.append(os.path.dirname(os.path.abspath(os.__file__)))
    return tuple(sorted({os.path.normcase(os.path.abspath(r)) for r in roots if r}))


def install_audit_hook(bot_dir: str) -> None:
    """Install the sandbox hook. Call once, right before importing the bot."""
    import sysconfig

    # Writes are blocked from here on, and importlib only tolerates OSError when caching
    # bytecode, so never let it try (a blocked os.mkdir would fail the import instead).
    sys.dont_write_bytecode = True

    norm = os.path.normcase
    absp = os.path.abspath
    sep = os.sep
    getframe = sys._getframe
    code_type = type(install_audit_hook.__code__)

    bot_root = norm(absp(bot_dir))
    harness_root = norm(_HERE)
    runner_file = norm(absp(__file__))
    lib_roots = _lib_roots()
    std = norm(absp(sysconfig.get_paths()["stdlib"]))
    importlib_dir = os.path.join(std, "importlib")
    bootstrap_external = os.path.join(importlib_dir, "_bootstrap_external.py")
    # The only places allowed to compile/exec code from strings: code generated from validated
    # identifiers (namedtuple, dataclasses), or compile-only (ast.parse, and ForwardRef, which
    # compiles its string eagerly; *evaluating* a ForwardRef is an exec and stays blocked).
    namedtuple_site = (os.path.join(std, "collections", "__init__.py"), "namedtuple")
    dataclass_sites = {(os.path.join(std, "dataclasses.py"), "_create_fn"),
                       (os.path.join(std, "dataclasses.py"), "add_fns_to_class")}
    exec_sites = frozenset({namedtuple_site, *dataclass_sites})
    compile_sites = frozenset({
        *exec_sites,
        (os.path.join(std, "typing.py"), "__init__"),                    # 3.12 ForwardRef
        (os.path.join(std, "annotationlib.py"), "__forward_code__"),     # 3.14 ForwardRef
        (os.path.join(std, "ast.py"), "parse"),
    })
    try:
        bot_modules = frozenset(
            name[:-3] if name.endswith(".py") else name
            for name in os.listdir(bot_dir)
            if name.endswith(".py") or os.path.isdir(os.path.join(bot_dir, name)))
    except OSError:
        bot_modules = frozenset()
    write_flags = (os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC
                   | getattr(os, "O_EXCL", 0))

    def under(path: str, root: str) -> bool:
        return path == root or path.startswith(root + sep)

    def where(frame) -> int:
        if frame is None:
            return _OTHER
        fn = frame.f_code.co_filename
        if type(fn) is not str:
            return _OTHER
        if fn.startswith("<frozen "):
            return _LIB
        if fn.startswith("<"):
            return _OTHER
        path = norm(absp(fn))
        if path == runner_file:
            return _RUNNER
        if under(path, bot_root):
            return _BOT
        if under(path, harness_root):
            return _HARNESS
        for root in lib_roots:
            if under(path, root):
                return _LIB
        return _OTHER

    def site_of(frame):
        if frame is None:
            return None
        code = frame.f_code
        fn = code.co_filename
        if type(fn) is not str or fn.startswith("<"):
            return (fn, code.co_name)
        return (norm(absp(fn)), code.co_name)

    def is_import_machinery(frame) -> bool:
        fn = frame.f_code.co_filename
        if type(fn) is not str:
            return False
        if fn.startswith("<frozen importlib"):
            return True
        return not fn.startswith("<") and under(norm(absp(fn)), importlib_dir)

    def real_source_file(filename) -> str | None:
        if type(filename) is not str or not filename.endswith(".py"):
            return None
        path = norm(absp(filename))
        for root in (bot_root, harness_root, *lib_roots):
            if under(path, root):
                return path
        return None

    def allowed_name(name: str) -> bool:
        if name in BOT_IMPORT_ALLOWLIST:
            return True
        return any(name.startswith(root + ".") for root in _SUBMODULES_TOO)

    def decide(rule: int, args: tuple, caller) -> bool:
        if rule == _R_OPEN:
            if len(args) < 3:
                return False
            mode, flags = args[1], args[2]
            if type(mode) is str:
                return not any(c in mode for c in "wax+")
            if mode is None and type(flags) is int:
                return not flags & write_flags
            return False
        if rule == _R_IMPORT:
            name = args[0] if args else None
            if type(name) is not str:
                return False
            if allowed_name(name) or name.partition(".")[0] in bot_modules:
                return True
            frame = caller
            while frame is not None and is_import_machinery(frame):
                frame = frame.f_back
            # Library code may import its own dependencies (e.g. chess.pgn -> asyncio);
            # bot code (or code from strings) may not.
            return where(frame) in (_LIB, _HARNESS, _RUNNER)
        if rule == _R_COMPILE:
            if site_of(caller) in compile_sites:
                return True
            if len(args) < 2:
                return False
            source, path = args[0], real_source_file(args[1])
            if path is None or type(source) not in (bytes, str):
                return False
            # Importing a real file: the source must be that file's exact content.
            if type(source) is str:
                source = source.encode("utf-8")
            with open(path, "rb") as f:
                return f.read() == source
        if rule == _R_EXEC:
            code = args[0] if args else None
            if type(code) is not code_type:
                return False
            fn = code.co_filename
            if type(fn) is str and (fn.startswith("<frozen ") or real_source_file(fn)):
                return True
            return site_of(caller) in exec_sites
        if rule == _R_FRAME:
            return where(caller) == _RUNNER   # only the runner's own traceback formatting
        if rule == _R_GETATTR:
            name = args[1] if len(args) > 1 else None
            if type(name) is not str or name in _FRAME_ATTRS:
                return where(caller) == _RUNNER   # frames: tracebacks, generators, coroutines
            return where(caller) in (_LIB, _HARNESS, _RUNNER)   # e.g. inspect, annotationlib
        if rule == _R_SETATTR:
            return where(caller) in (_LIB, _HARNESS, _RUNNER)
        if rule == _R_MARSHAL:
            if caller is None:
                return False
            fn = caller.f_code.co_filename
            return type(fn) is str and (
                fn.startswith("<frozen importlib._bootstrap_external")
                or (not fn.startswith("<") and norm(absp(fn)) == bootstrap_external))
        return False

    busy = False

    def hook(event, args):
        nonlocal busy
        if busy:   # an event raised while the hook itself is deciding
            if type(event) is str and event in _NESTED_OK:
                if event != "open" or decide(_R_OPEN, args, None):
                    return
            raise RuntimeError(f"{SANDBOX_BLOCKED}: nested event")
        if type(event) is not str:
            raise RuntimeError(f"{SANDBOX_BLOCKED}: non-str event")
        if event in _ALWAYS_BLOCKED or event.startswith(_BLOCKED_PREFIXES):
            raise RuntimeError(f"{SANDBOX_BLOCKED}: {event[:80]}")
        rule = _RULES.get(event)
        if rule is None:
            return
        if type(args) is not tuple:
            raise RuntimeError(f"{SANDBOX_BLOCKED}: {event}")
        busy = True
        try:
            try:
                caller = getframe(1)   # the Python frame that raised the event
            except ValueError:
                caller = None
            ok = decide(rule, args, caller)
        except Exception:  # noqa: BLE001 - any doubt means "no"
            ok = False
        finally:
            caller = None
            busy = False
        if not ok:
            raise RuntimeError(f"{SANDBOX_BLOCKED}: {event}")

    sys.addaudithook(hook)


def _format_exception(exc: BaseException) -> str:
    """Traceback text for the referee, built without the traceback module.

    Frames are reachable only from this file once the audit hook is installed, so the runner
    walks the traceback itself. Bot-controlled text (str(exc)) is fetched without privilege.
    """
    lines = []
    try:
        tb = BaseException.__traceback__.__get__(exc)
        entries = []
        while type(tb) is _TracebackType and len(entries) < 200:
            code = tb.tb_frame.f_code
            entries.append((code.co_filename, tb.tb_lineno, code.co_name))
            tb = tb.tb_next
        if entries:
            lines.append("Traceback (most recent call last):\n")
        for filename, lineno, name in entries:
            lines.append(f'  File "{filename}", line {lineno}, in {name}\n')
            source = linecache.getline(filename, lineno).strip()
            if source:
                lines.append(f"    {source}\n")
    except BaseException:  # noqa: BLE001
        lines.append("(traceback unavailable)\n")
    etype = type(exc)
    name = etype.__qualname__
    if etype.__module__ not in ("builtins", "__main__"):
        name = f"{etype.__module__}.{name}"
    try:
        text = str(exc)
    except BaseException:  # noqa: BLE001
        text = "<exception str() failed>"
    if isinstance(exc, SyntaxError):
        lines.append(f'  File "{exc.filename}", line {exc.lineno}\n    {(exc.text or "").strip()}\n')
        text = exc.msg if isinstance(exc.msg, str) else text
    lines.append(f"{name}: {text}\n" if text else f"{name}\n")
    return "".join(lines)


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
        except Exception as exc:
            self.send({"t": "error", "id": gid, "kind": "exception",
                       "msg": _tail("bad go message from referee:\n" + _format_exception(exc))})
            return
        try:
            result = self.get_move(board, time_left, inc)
        except BaseException as exc:  # includes SystemExit/KeyboardInterrupt from the bot
            self.send({"t": "error", "id": gid, "kind": "exception",
                       "msg": _tail(_format_exception(exc))})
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
        install_audit_hook(self.bot_dir)   # from here on the bot's process is sandboxed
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
        except BaseException as exc:
            self.startup_error = _tail(_format_exception(exc))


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
