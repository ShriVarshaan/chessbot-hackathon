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

import importlib.machinery  # noqa: E402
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
# Runtime audit hook (PEP 578): a TRIPWIRE behind the static checker (harness/rules.py).
#
# Installed right before bot.py is imported; CPython offers no way to remove it. It is NOT the
# security boundary. It stops the tricks a static checker can't see in ordinary bot code: code
# from strings, frame walking, process/thread/socket creation, writes, ctypes, non-allowlisted
# imports. A blocked event raises RuntimeError("blocked by arena sandbox: <event>").
#
# What it can NOT stop (known residuals, deliberately not chased further):
#   - A bot that defeats the static checker can reach any stdlib module via the import
#     machinery without an import event (importlib, `_bootstrap`), and can reach native code
#     in-process; only the container (no network, read-only, pids-limit 2, cap-drop,
#     non-root, 512 MB) confines it.
#   - F4: library code exec'd outside the genuine import machinery (e.g. a real stdlib file's
#     exact bytes compiled and exec'd into a bot namespace) gets library identity; it is a
#     known, deliberately unfixed gap. Only its effects that raise audit events are judged.
#   - Library callbacks can still launder calls to bot-chosen callables (e.g. a __reduce__
#     result called by copy); imports laundered that way are judged as the bot's (M3), and
#     every other capability still has to pass its own event.
#   - CPython raises no event for some primitives (e.g. _posixsubprocess.fork_exec,
#     os.memfd_create, os.write to any fd); pids-limit and the read-only container cover them.
#
# How it is built (T01b):
#   I1  Nothing mutable is read while deciding. install_audit_hook copies every table into
#       immutable closure locals and aliases every builtin it uses; the nested functions contain
#       no LOAD_GLOBAL at all (a unit test disassembles them). Rebinding module globals,
#       builtins, os.path, sys._getframe, gc.* ... after install changes nothing.
#   I2  No Python-level stdlib calls while deciding: paths go through a string-only normaliser
#       written here; roots are precomputed. The trusted string-compile sites are pinned:
#       namedtuple must match its exact template; dataclasses must be running
#       dataclasses._process_class of the genuine module (F1: f_globals identity, and every
#       dataclasses global, class dict and builtin unchanged since install), with only exact
#       dataclasses.Field objects whose stored names are identifiers.
#   I3  No privileged window: the hook finds its caller through a traceback it raises itself,
#       and the one nested event that access causes is matched by object identity (a one-shot
#       token nobody else can hold). Every other nested event (a GC finalizer, a signal
#       handler) is judged like any other event. gc is disabled while deciding; any change of
#       that state fails closed.
#   M1  Bot modules load from .py source only (no sourceless .pyc, no cached bytecode), and
#       marshal.loads is allowed only for the stdlib SourceFileLoader reading a library
#       source's own __pycache__/<stem>.<cache_tag>.pyc (F2).
#   M2  bot_modules lists only names that really resolve into the bot folder.
#   M3  Library code may import its dependencies only with an `import` statement, so a bot
#       callable smuggled into a library callback (copy's __reduce__ -> __import__) is judged
#       as bot code. The one exception is the codec registry: encodings.search_function
#       importing a module of the stdlib encodings package (F3).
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
_R_IMPORT, _R_COMPILE, _R_EXEC, _R_OPEN, _R_FRAME, _R_GETATTR, _R_SETATTR, _R_MARSHAL, \
    _R_NEWCODE = range(9)
_RULES = {
    "import": _R_IMPORT, "compile": _R_COMPILE, "exec": _R_EXEC, "open": _R_OPEN,
    "sys._getframe": _R_FRAME, "object.__getattr__": _R_GETATTR,
    "object.__setattr__": _R_SETATTR, "object.__delattr__": _R_SETATTR,
    "marshal.loads": _R_MARSHAL, "marshal.load": _R_MARSHAL,
    "code.__new__": _R_NEWCODE, "function.__new__": _R_NEWCODE,
}
# Audited attributes that hand out frames: only the runner's own traceback formatting may read
# them. Every other audited attribute (__code__, __defaults__, gi_code, ...) is fine for library
# code (inspect, annotationlib, dataclasses) but not for bot code.
_FRAME_ATTRS = frozenset({"tb_frame", "gi_frame", "cr_frame", "ag_frame", "f_back", "f_code"})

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
    return tuple(os.path.abspath(r) for r in roots if r)


class _SourceOnlyLoader(importlib.machinery.SourceFileLoader):
    """Loads bot modules from their .py source only: never from cached bytecode (M1)."""

    def path_stats(self, path):
        raise OSError("bytecode caching is disabled for bot modules")


def install_audit_hook(bot_dir: str) -> None:
    """Sandbox the rest of this process. Call once, right before importing the bot.

    `bot_dir` should already be on sys.path (at the end), so that bot module names can be
    resolved the way `import` will resolve them.
    """
    import dataclasses
    import dis
    import gc
    import io as _io
    import sysconfig
    from types import CodeType, FrameType, MappingProxyType

    # Writes are blocked from here on, and importlib only tolerates OSError when caching
    # bytecode, so never let it try (a blocked os.mkdir would fail the import instead).
    sys.dont_write_bytecode = True

    # ---- builtins and C functions, bound once (I1) ----------------------------------------
    _type, _str, _bytes, _tuple, _dict, _len = type, str, bytes, tuple, dict, len
    _RuntimeError, _ValueError, _Exception = RuntimeError, ValueError, Exception
    _ImportError, int_type = ImportError, int
    _open = _io.open
    gc_disable, gc_enable, gc_isenabled = gc.disable, gc.enable, gc.isenabled
    frame_type, code_type = FrameType, CodeType
    source_file_loader = importlib.machinery.SourceFileLoader
    field_type = dataclasses.Field                    # the original class, not a later rebinding
    field_name_slot = dataclasses.Field.__dict__["name"]   # its slot descriptor: reads no bot code
    # F1: the dataclasses compile site is trusted only while it runs the genuine module, and
    # only while nothing that feeds its source generation has been swapped: every module
    # global, every class dict of a class it defines (e.g. _FuncBuilder), every builtin.
    import builtins as _builtins
    missing = object()
    dc_globals = dataclasses.__dict__
    dc_get = dc_globals.get
    dc_snapshot = _tuple(dc_globals.items())
    dc_class_snapshots = _tuple(
        (value.__dict__.get, _tuple(value.__dict__.items()))
        for value in dc_globals.values()
        if isinstance(value, type) and value.__module__ == "dataclasses")
    builtins_get = _builtins.__dict__.get
    builtins_snapshot = _tuple(_builtins.__dict__.items())
    cache_tag = sys.implementation.cache_tag
    cache_tag = cache_tag.lower() if os.name == "nt" else cache_tag
    import_name_op = dis.opmap["IMPORT_NAME"]
    windows = os.name == "nt"
    sep = "\\" if windows else "/"

    def normpath(path):
        """Absolute, normalised (and case-folded on Windows) path, or None. Pure string work:
        relative paths and paths climbing above their root are rejected."""
        if _type(path) is not _str or not path:
            return None
        if windows:
            path = path.replace("/", "\\")
            if path.startswith("\\\\"):
                head, rest = "\\\\", path[2:]
            elif _len(path) >= 3 and path[1] == ":" and path[2] == "\\":
                head, rest = path[:3], path[3:]
            else:
                return None
            parts = rest.split("\\")
        else:
            if not path.startswith("/"):
                return None
            head, parts = "/", path[1:].split("/")
        out = []
        for part in parts:
            if part == "" or part == ".":
                continue
            if part == "..":
                if not out:
                    return None
                out.pop()
                continue
            out.append(part)
        result = head + sep.join(out)
        return result.lower() if windows else result

    # ---- roots and sites, precomputed (I2) --------------------------------------------------
    def norm_now(path):   # install time only
        return normpath(os.path.abspath(path))

    bot_root = norm_now(bot_dir)
    harness_root = norm_now(_HERE)
    runner_file = norm_now(__file__)
    lib_roots = _tuple(sorted({r for r in (norm_now(p) for p in _lib_roots()) if r}))
    std = norm_now(sysconfig.get_paths()["stdlib"])
    bot_prefix = bot_root + sep
    harness_prefix = harness_root + sep
    lib_prefixes = _tuple(r + sep for r in lib_roots)
    importlib_prefix = std + sep + "importlib" + sep
    bootstrap_external = importlib_prefix + "_bootstrap_external.py"
    dataclasses_file = std + sep + "dataclasses.py"
    encodings_prefix = std + sep + "encodings" + sep
    encodings_search = (encodings_prefix + "__init__.py", "search_function")
    namedtuple_site = (std + sep + "collections" + sep + "__init__.py", "namedtuple")
    dataclass_sites = frozenset({(dataclasses_file, "_create_fn"),            # 3.12
                                 (dataclasses_file, "add_fns_to_class")})     # 3.13+
    compile_only_sites = frozenset({
        (std + sep + "typing.py", "__init__"),                    # 3.12 ForwardRef: compile only
        (std + sep + "annotationlib.py", "__forward_code__"),     # 3.14 ForwardRef: compile only
        (std + sep + "ast.py", "parse"),
    })
    # code.replace()/types.FunctionType are used by these stdlib functions only.
    newcode_sites = frozenset({
        (std + sep + "types.py", "coroutine"),
        (std + sep + "annotationlib.py", "call_annotate_function"),
    })
    always_blocked = frozenset(_ALWAYS_BLOCKED)
    blocked_prefixes = _tuple(_BLOCKED_PREFIXES)
    rules_get = MappingProxyType(_dict(_RULES)).get
    frame_attrs = frozenset(_FRAME_ATTRS)
    allowlist = frozenset(BOT_IMPORT_ALLOWLIST)
    submodule_prefixes = _tuple(sorted(n + "." for n in _SUBMODULES_TOO))
    write_flags = (os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC
                   | getattr(os, "O_EXCL", 0))
    blocked = SANDBOX_BLOCKED
    r_import, r_compile, r_exec, r_open = _R_IMPORT, _R_COMPILE, _R_EXEC, _R_OPEN
    r_frame, r_getattr, r_setattr, r_marshal, r_newcode = (
        _R_FRAME, _R_GETATTR, _R_SETATTR, _R_MARSHAL, _R_NEWCODE)
    k_bot, k_runner, k_harness, k_lib, k_other = _BOT, _RUNNER, _HARNESS, _LIB, _OTHER
    trusted_callers = frozenset({_LIB, _HARNESS, _RUNNER})

    # ---- bot folder: source-only finder (M1) and real bot module names (M2) ---------------
    source_only_hook = importlib.machinery.FileFinder.path_hook((_SourceOnlyLoader, [".py"]))

    def bot_path_hook(path):
        # Pure string work too: monkeypatching os.path must not steer bot paths elsewhere
        # (if it did, the marshal rule still refuses any bot bytecode).
        p = normpath(path)
        if p is not None and (p == bot_root or p.startswith(bot_prefix)):
            return source_only_hook(path)
        raise _ImportError("not the bot folder")

    sys.path_hooks.insert(0, bot_path_hook)
    for key in list(sys.path_importer_cache):
        p = normpath(os.path.abspath(key)) if key else None
        if p is not None and (p == bot_root or p.startswith(bot_prefix)):
            del sys.path_importer_cache[key]

    names = set()
    try:
        for entry in os.listdir(bot_dir):
            stem = entry[:-3] if entry.endswith(".py") else entry
            if stem.isidentifier():
                names.add(stem)
    except OSError:
        pass
    found = set()
    for name in names:
        try:
            spec = importlib.util.find_spec(name)
        except (ImportError, ValueError, AttributeError):
            continue
        if spec is None:
            continue
        places = [spec.origin] if spec.origin else list(spec.submodule_search_locations or ())
        if places and all((normpath(os.path.abspath(p)) or "").startswith(bot_prefix)
                          for p in places if isinstance(p, str)):
            found.add(name)
    bot_modules = frozenset(found)

    # ---- decision helpers (closure locals only from here on) -------------------------------
    def where(frame):
        if frame is None:
            return k_other
        fn = frame.f_code.co_filename
        if _type(fn) is not _str:
            return k_other
        if fn.startswith("<frozen "):
            return k_lib
        p = normpath(fn)
        if p is None:
            return k_other
        if p == runner_file:
            return k_runner
        if p.startswith(bot_prefix):
            return k_bot
        if p.startswith(harness_prefix):
            return k_harness
        if p.startswith(lib_prefixes):
            return k_lib
        return k_other

    def site_of(frame):
        if frame is None:
            return None
        code = frame.f_code
        p = normpath(code.co_filename)
        return (p, code.co_name) if p is not None else None

    def is_import_machinery(frame):
        fn = frame.f_code.co_filename
        if _type(fn) is not _str:
            return False
        if fn.startswith("<frozen importlib"):
            return True
        p = normpath(fn)
        return p is not None and p.startswith(importlib_prefix)

    def real_source(filename):
        p = normpath(filename)
        if p is None or not p.endswith(".py"):
            return None
        if p.startswith(bot_prefix) or p.startswith(harness_prefix) or p.startswith(lib_prefixes):
            return p
        return None

    def open_ok(args):
        if _len(args) < 3:
            return False
        mode, flags = args[1], args[2]
        if _type(mode) is _str:
            return not ("w" in mode or "a" in mode or "x" in mode or "+" in mode)
        if mode is None and _type(flags) is int_type:
            return not flags & write_flags
        return False

    def allowed_name(name):
        return name in allowlist or name.startswith(submodule_prefixes)

    def namedtuple_ok(source):
        # The one shape collections.namedtuple compiles:
        #   lambda _cls, a, b: _tuple_new(_cls, (a, b))     (one field: "a," / zero: "")
        if _type(source) is _bytes:
            try:
                source = source.decode("utf-8")
            except _ValueError:
                return False
        if _type(source) is not _str:
            return False
        pre, mid, end = "lambda _cls, ", ": _tuple_new(_cls, (", "))"
        if not (source.startswith(pre) and source.endswith(end)):
            return False
        body = source[_len(pre):_len(source) - _len(end)]
        i = body.find(mid)
        if i < 0:
            return False
        first, second = body[:i], body[i + _len(mid):]
        if first != second:
            return False
        if first == "":
            return True
        single = first.endswith(",")
        parts = (first[:-1] if single else first).split(", ")
        if single and _len(parts) != 1:
            return False
        for part in parts:
            if not part.isidentifier():
                return False
        return True

    def dataclasses_untouched():
        for key, value in dc_snapshot:
            if dc_get(key, missing) is not value:
                return False
        for get, items in dc_class_snapshots:
            for key, value in items:
                if get(key, missing) is not value:
                    return False
        for key, value in builtins_snapshot:
            if builtins_get(key, missing) is not value:
                return False
        return True

    def dataclass_ok(caller):
        # The site must be running for dataclasses._process_class (not called directly), and
        # every field it generates code from must be a plain dataclasses.Field (exactly that
        # class: a subclass could compute `name`) whose slot-stored name is an identifier equal
        # to its key. Those names are all that dataclasses interpolates into the source; the
        # `fields` dict also holds every inherited field (from bases' __dataclass_fields__).
        frame, depth = caller.f_back, 0
        while frame is not None and depth < 4:
            code = frame.f_code
            if normpath(code.co_filename) != dataclasses_file:
                return False
            if code.co_name == "_process_class":
                if frame.f_globals is not dc_globals:      # a re-exec'd copy of dataclasses.py
                    return False
                if not dataclasses_untouched():
                    return False
                fields = frame.f_locals.get("fields")
                if _type(fields) is not _dict:
                    return False
                for key, field in fields.items():
                    if _type(key) is not _str or not key.isidentifier():
                        return False
                    if _type(field) is not field_type:
                        return False
                    name = field_name_slot.__get__(field, field_type)
                    if _type(name) is not _str or name != key:
                        return False
                return True
            frame, depth = frame.f_back, depth + 1
        return False

    def decide(rule, args, caller):
        if rule == r_import:
            name = args[0] if args else None
            if _type(name) is not _str:
                return False
            if allowed_name(name) or name.partition(".")[0] in bot_modules:
                return True
            frame = caller
            while frame is not None and is_import_machinery(frame):
                frame = frame.f_back
            if where(frame) not in trusted_callers:
                return False
            # M3: library code imports its dependencies with an `import` statement. Anything
            # else (a library function calling a callable it was handed, e.g. copy calling a
            # bot's __reduce__ result __import__) is judged as the bot's own import.
            code = frame.f_code.co_code
            i = frame.f_lasti
            if 0 <= i < _len(code) and code[i] == import_name_op:
                return True
            # F3: codec lookups only: the stdlib's encodings.search_function importing a module
            # of the stdlib encodings package (an extension's filename must be in there too).
            if name.startswith("encodings.") and site_of(frame) == encodings_search:
                filename = args[1] if _len(args) > 1 else None
                if filename is None:
                    return True
                p = normpath(filename)
                return p is not None and p.startswith(encodings_prefix)
            return False
        if rule == r_compile:
            site = site_of(caller)
            if site in compile_only_sites:
                return True
            if site == namedtuple_site:
                return namedtuple_ok(args[0] if args else None)
            if site in dataclass_sites:
                return dataclass_ok(caller)
            if _len(args) < 2:
                return False
            source, path = args[0], real_source(args[1])
            if path is None:
                return False
            if _type(source) is _str:
                source = source.encode("utf-8")
            elif _type(source) is not _bytes:
                return False
            # Compiling a real file: the source must be exactly that file's content.
            with _open(args[1], "rb") as f:
                return f.read() == source
        if rule == r_exec:
            code = args[0] if args else None
            if _type(code) is not code_type:
                return False
            fn = code.co_filename
            if _type(fn) is _str and (fn.startswith("<frozen ") or real_source(fn) is not None):
                return True
            site = site_of(caller)
            if site == namedtuple_site:
                return True          # its source was matched against the template at compile
            if site in dataclass_sites:
                return dataclass_ok(caller)
            return False
        if rule == r_frame:
            return where(caller) == k_runner   # only the runner's own traceback formatting
        if rule == r_getattr:
            name = args[1] if _len(args) > 1 else None
            if _type(name) is not _str or name in frame_attrs:
                return where(caller) == k_runner
            return where(caller) in trusted_callers    # e.g. inspect, annotationlib
        if rule == r_setattr:
            return where(caller) in trusted_callers
        if rule == r_newcode:
            return site_of(caller) in newcode_sites
        if rule == r_marshal:
            # Only the stdlib's own SourceFileLoader reading a library module's cached bytecode.
            if caller is None or caller.f_code.co_name != "_compile_bytecode":
                return False
            fn = caller.f_code.co_filename
            if not (fn == "<frozen importlib._bootstrap_external>"
                    or normpath(fn) == bootstrap_external):
                return False
            loader_frame = caller.f_back
            if loader_frame is None or loader_frame.f_code.co_qualname != "SourceLoader.get_code":
                return False
            local = loader_frame.f_locals
            if _type(local.get("self")) is not source_file_loader:
                return False
            source_path = normpath(local.get("source_path"))
            if source_path is None or not source_path.startswith(lib_prefixes):
                return False
            # F2: and the bytecode must come from that source's own __pycache__ entry
            # (<dir>/__pycache__/<stem>.<cache_tag>[.opt-N].pyc), never from elsewhere.
            cut = source_path.rfind(sep)
            base = source_path[cut + 1:]
            if not base.endswith(".py"):
                return False
            expected = (source_path[:cut] + sep + "__pycache__" + sep + base[:-3] + "."
                        + cache_tag)
            bytecode_path = normpath(local.get("bytecode_path"))
            if bytecode_path is None or not bytecode_path.startswith(expected):
                return False
            rest = bytecode_path[_len(expected):]
            return rest == ".pyc" or (rest.startswith(".opt-") and rest.endswith(".pyc")
                                      and sep not in rest)
        return False

    # ---- the hook ---------------------------------------------------------------------------
    class _Probe(_Exception):
        pass

    token = None   # the one traceback whose tb_frame read the hook itself is doing

    def hook(event, args):
        nonlocal token
        if _type(event) is not _str:
            raise _RuntimeError(blocked + ": non-str event")
        if token is not None:
            # Armed only around the hook's own `tb.tb_frame` read. The matching event is
            # recognised by identity; anything else arriving now (a finalizer, a signal
            # handler) fails closed.
            mine = (event == "object.__getattr__" and _type(args) is _tuple and _len(args) == 2
                    and args[0] is token)
            token = None
            if mine:
                return
            raise _RuntimeError(blocked + ": nested event")
        if event in always_blocked or event.startswith(blocked_prefixes):
            raise _RuntimeError(blocked + ": " + event[:80])
        rule = rules_get(event)
        if rule is None:
            return
        if _type(args) is not _tuple:
            raise _RuntimeError(blocked + ": " + event)
        if rule == r_open:
            if open_ok(args):
                return
            raise _RuntimeError(blocked + ": " + event)
        if (rule == r_getattr and _len(args) == 2 and _type(args[0]) is frame_type
                and _type(args[1]) is _str and args[1] == "f_code"):
            return   # code of a frame: harmless, and bots can't get frames in the first place
        ok = False
        was_enabled = gc_isenabled()
        gc_disable()
        try:
            try:
                raise _Probe
            except _Probe as probe:
                tb = probe.__traceback__
            token = tb
            here = tb.tb_frame          # consumes the token (see above)
            if token is not None:       # our own event never arrived: fail closed
                token = None
            else:
                caller = here.f_back    # the frame that raised `event`
                ok = decide(rule, args, caller)
            if gc_isenabled():          # someone re-enabled gc while we were deciding
                ok = False
        except _Exception:
            ok = False
        finally:
            token = None
            tb = here = caller = None
            if was_enabled:
                gc_enable()
        if not ok:
            raise _RuntimeError(blocked + ": " + event)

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
        if self.bot_dir not in sys.path:
            sys.path.append(self.bot_dir)  # END of sys.path: never shadows stdlib/chess
        install_audit_hook(self.bot_dir)   # from here on the bot's process is sandboxed
        try:
            path = os.path.join(self.bot_dir, "bot.py")
            spec = importlib.util.spec_from_file_location(
                "bot", path, loader=_SourceOnlyLoader("bot", path))   # never a cached .pyc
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
