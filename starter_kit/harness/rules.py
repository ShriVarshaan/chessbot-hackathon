"""Static submission rules: file layout checks plus an AST allowlist checker.

Shared by the participants' ``check.py`` and the arena checker, so it must not
import ``arena``. Its job is fairness and helping beginners; the sandbox
container is the real security boundary. Even so, the known bypasses are closed.

This module never imports (or executes) anything from a submission or from the
modules a submission mentions. What stdlib modules re-export is read from the
static table in ``_reexports.py``.
"""
from __future__ import annotations

import ast
import os
import re
import sys
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

from ._reexports import REEXPORTS

__all__ = ["Finding", "check_submission", "check_source"]


@dataclass(frozen=True)
class Finding:
    rule: str          # rule id, e.g. "IMPORT_NOT_ALLOWED"
    path: str          # relative path inside the submission, "/"-separated
    line: int          # 0 for file-level findings
    message: str       # plain-English, beginner-friendly
    hint: str          # how to fix it


# --------------------------------------------------------------------------- constants

ALLOWED_TOPS = frozenset({
    "math", "random", "time", "itertools", "functools", "collections", "heapq", "bisect",
    "dataclasses", "enum", "array", "copy", "statistics", "string", "re", "typing",
    "operator", "sys", "__future__",
})
# Top-level packages whose members we know about (via the static table).
LOOKUP_TOPS = ALLOWED_TOPS | {"os", "chess"}
CHESS_BANNED_SUBMODULES = frozenset({"engine", "polyglot", "syzygy", "gaviota", "svg", "variant"})
SYS_OK = frozenset({"setrecursionlimit", "getrecursionlimit", "maxsize", "getsizeof", "version_info"})
TYPING_BAD = frozenset({"get_type_hints", "ForwardRef", "evaluate_forward_ref"})
STRING_BAD = frozenset({"Formatter"})
# Module names that must never be reachable as an attribute of something unknown.
RESTRICTED_MODNAMES = frozenset({"os", "sys", "typing", "operator"})
STAR_RESTRICTED = frozenset({"sys", "typing", "operator", "string"})

BANNED_BUILTINS = frozenset({"__import__", "exec", "eval", "compile", "globals", "locals", "vars",
                             "breakpoint", "input", "memoryview", "open", "help"})
DYN_NAMES = frozenset({"getattr", "setattr", "delattr", "hasattr"})
ATTRGETTERS = frozenset({"attrgetter", "methodcaller"})
ALLOWED_DUNDERS = frozenset({"__init__", "__name__", "__class__", "__doc__", "__len__", "__iter__",
                             "__next__", "__eq__", "__lt__", "__le__", "__gt__", "__ge__",
                             "__hash__", "__repr__", "__str__", "__file__"})
STORE_DUNDERS = frozenset({"__slots__", "__all__", "__version__"})
# Exact CPython frame / traceback / generator / coroutine / async-generator attributes.
FRAME_NAMES = frozenset({
    "f_back", "f_builtins", "f_code", "f_globals", "f_lasti", "f_lineno", "f_locals", "f_trace",
    "f_trace_lines", "f_trace_opcodes", "f_generator",
    "tb_frame", "tb_lasti", "tb_lineno", "tb_next",
    "gi_code", "gi_frame", "gi_running", "gi_suspended", "gi_yieldfrom",
    "cr_await", "cr_code", "cr_frame", "cr_origin", "cr_running", "cr_suspended",
    "ag_await", "ag_code", "ag_frame", "ag_running", "ag_suspended",
})

RESERVED_MODULE_NAMES = (frozenset(sys.stdlib_module_names)
                         | {"chess", "harness", "runner", "supervisor", "sitecustomize", "usercustomize"})
FILENAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.py)?$")
DUNDER_STRING_RE = re.compile(r"__\w+__")
DUNDER_DOTTED_RE = re.compile(r"\.\s*__\w+__")
COOKIE_RE = re.compile(r"^[ \t\f]*#.*?coding[:=][ \t]*([-\w.]+)")

_REASONS = {
    "subprocess": "starts other programs", "socket": "uses the network", "ctypes": "calls raw system code",
    "_ctypes": "calls raw system code", "multiprocessing": "starts extra processes",
    "threading": "starts background threads", "_thread": "starts background threads",
    "concurrent": "starts background workers", "asyncio": "runs background tasks",
    "signal": "interferes with the referee's timers", "_signal": "interferes with the referee's timers",
    "importlib": "loads code dynamically", "_imp": "loads code dynamically",
    "pickle": "can run hidden code when loading", "marshal": "can run hidden code when loading",
    "timeit": "runs strings as code", "cProfile": "runs strings as code", "pydoc": "loads code dynamically",
    "gc": "pokes at the interpreter's memory", "inspect": "pokes at the interpreter's internals",
    "builtins": "reaches Python's built-in functions directly", "posix": "calls the operating system",
    "_posixsubprocess": "starts other programs", "os": "can run commands and touch files",
}
_BOOK_MSG = {
    "polyglot": "(opening-book reader) isn't allowed - embed your own opening moves in a dict instead.",
    "engine": "(talks to chess engines) isn't allowed - write your own search instead.",
    "syzygy": "(endgame tablebases) isn't allowed - write your own endgame logic instead.",
    "gaviota": "(endgame tablebases) isn't allowed - write your own endgame logic instead.",
}
_CHESS_HINT = ("Use `import chess` (and `chess.pgn` if you need game files). Everything else in "
               "python-chess is switched off.")
_POLYGLOT_HINT = ("Embed your own opening moves in a dict. If you only need a position hash, use "
                  "hash(board.fen()) or your own Zobrist table.")
_STD_STREAMS = frozenset({"stdout", "stderr", "stdin", "argv", "__stdout__", "__stderr__"})


def _is_dunder(name: str) -> bool:
    return len(name) > 4 and name.startswith("__") and name.endswith("__")


# A problem is (rule, message, hint).
Problem = tuple[str, str, str]


def _extra_ok(mod: str, extra: Iterable[str]) -> bool:
    return any(mod == e or mod.startswith(e + ".") for e in extra)


def _is_local_name(mod: str, local: set[str]) -> bool:
    top = mod.split(".")[0]
    return mod in local and top not in RESERVED_MODULE_NAMES


def _import_problem(mod: str, local_modules: set[str], extra: tuple[str, ...]) -> Optional[Problem]:
    """Why importing ``mod`` (absolute dotted name) is not allowed, or None."""
    top = mod.split(".")[0]
    if top == "chess":
        if mod == "chess" or mod == "chess.pgn" or mod.startswith("chess.pgn."):
            return None
        sub = mod.split(".")[1]
        why = _BOOK_MSG.get(sub, "isn't allowed - only `chess` and `chess.pgn` can be used.")
        return ("BANNED_CHESS_MODULE", f"`{mod}` {why}", _POLYGLOT_HINT if sub == "polyglot" else _CHESS_HINT)
    if top == "os":
        if mod == "os.path" or mod.startswith("os.path."):
            return None
        return ("IMPORT_NOT_ALLOWED",
                f"`{mod}` isn't allowed - `os` can run commands and touch files.",
                "If you only need path helpers, use `import os.path` instead.")
    if top in ALLOWED_TOPS or _extra_ok(mod, extra):
        return None
    if _is_local_name(mod, local_modules) or (top in local_modules and top not in RESERVED_MODULE_NAMES):
        return None
    reason = _REASONS.get(top)
    msg = f"`{mod}` isn't allowed" + (f" - it {reason}." if reason else " in submissions.")
    return ("IMPORT_NOT_ALLOWED", msg,
            "Only chess, chess.pgn, math, random, time, itertools, functools, collections, heapq, "
            "bisect, dataclasses, enum, array, copy, statistics, string, re, typing, operator, sys, "
            "os.path and your own files can be imported. Write the part you need yourself.")


def _member_problem(mod: str, attr: str, local_modules: set[str], extra: tuple[str, ...]) -> Optional[Problem]:
    """Why ``mod.attr`` (``mod`` is a known stdlib/chess module) is not allowed, or None."""
    if _is_dunder(attr):
        return None  # reported as DUNDER_ACCESS by the caller
    if mod == "sys" and attr not in SYS_OK:
        if attr in _STD_STREAMS:
            return ("RESTRICTED_ATTR", f"`sys.{attr}` isn't allowed.",
                    "Plain print() is captured to your log, so use print(...) instead of writing to sys streams.")
        return ("RESTRICTED_ATTR", f"`sys.{attr}` isn't allowed - it gives access to the interpreter's internals.",
                "From `sys` you can use setrecursionlimit, getrecursionlimit, maxsize, getsizeof and version_info.")
    if mod == "os" and attr != "path":
        return ("IMPORT_NOT_ALLOWED", f"`os.{attr}` isn't allowed - `os` can run commands and touch files.",
                "Only `os.path` is allowed.")
    if mod == "typing" and attr in TYPING_BAD:
        return ("RESTRICTED_ATTR", f"`typing.{attr}` isn't allowed - it can evaluate text as code.",
                "Leave the type hints as plain annotations; you don't need to resolve them at runtime.")
    if mod == "string" and attr in STRING_BAD:
        return ("RESTRICTED_ATTR", f"`string.{attr}` isn't allowed - it can look up attributes by name.",
                "Use f-strings or str.format for text formatting.")
    if mod == "chess" and attr in CHESS_BANNED_SUBMODULES:
        why = _BOOK_MSG.get(attr, "isn't allowed - only `chess` and `chess.pgn` can be used.")
        return ("BANNED_CHESS_MODULE", f"`chess.{attr}` {why}",
                _POLYGLOT_HINT if attr == "polyglot" else _CHESS_HINT)
    if attr.startswith("_"):
        return ("RESTRICTED_ATTR", f"`{mod}.{attr}` is a private name inside the `{mod}` module and isn't allowed.",
                "Use only the public names of the module.")
    real = REEXPORTS.get(mod, {}).get(attr)
    if real is not None:
        return _import_problem(real, local_modules, extra)
    return None


# --------------------------------------------------------------------------- AST visitor

class _Checker(ast.NodeVisitor):
    def __init__(self, tree: ast.AST, relpath: str, local_modules: set[str], extra: tuple[str, ...],
                 exports: dict[str, dict[str, str]]):
        self.path = relpath
        self.local = local_modules
        self.extra = extra
        self.exports = exports
        self.findings: list[Finding] = []
        self.alias: dict[str, str] = {}        # name -> qualified module (stdlib, chess or team module)
        self.ag_names: set[str] = set()        # names bound to operator.attrgetter/methodcaller
        self.approved: set[int] = set()
        self.ok_values: set[int] = set()       # nodes allowed to be a module (value of an attribute)
        self.memo: dict[int, Optional[str]] = {}
        self.keep: list[ast.AST] = []          # keeps parsed string annotations alive (ids are used as keys)
        self.func_depth = 0
        self._collect(tree)

    # -- reporting
    def add(self, rule: str, line: int, message: str, hint: str) -> None:
        self.findings.append(Finding(rule, self.path, line, message, hint))

    def add_problem(self, p: Problem, line: int) -> None:
        self.add(p[0], line, p[1], p[2])

    def _ip(self, mod: str) -> Optional[Problem]:
        return _import_problem(mod, self.local, self.extra)

    def _is_local(self, mod: str, level: int = 0) -> bool:
        return level > 0 or _is_local_name(mod.split(".")[0], self.local)

    def _abs(self, mod: str, level: int) -> str:
        if level == 0:
            return mod
        parts = self.path.split("/")[:-1]
        up = level - 1
        if up > len(parts):
            return mod
        base = parts[:len(parts) - up]
        return ".".join(base + ([mod] if mod else []))

    # -- alias collection (flow-insensitive, runs before visiting)
    def _collect(self, tree: ast.AST) -> None:
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    top = a.name.split(".")[0]
                    if self._is_local(a.name):
                        known = True
                    else:
                        known = top in LOOKUP_TOPS and self._ip(a.name) is None
                    if known:
                        if a.asname:
                            self.alias[a.asname] = a.name
                        else:
                            self.alias[top] = top
            elif isinstance(node, ast.ImportFrom):
                mod = self._abs(node.module or "", node.level)
                local = self._is_local(mod, node.level)
                for a in node.names:
                    n = a.name
                    bound = a.asname or n
                    if n == "*":
                        continue
                    if local:
                        child = f"{mod}.{n}" if mod else n
                        if child in self.local:
                            self.alias[bound] = child
                        elif self.exports.get(mod, {}).get(n):
                            self.alias[bound] = self.exports[mod][n]
                        elif mod not in self.exports and n in ALLOWED_TOPS and n not in RESTRICTED_MODNAMES:
                            self.alias[bound] = n   # no export info: assume a re-exported stdlib module
                    elif mod.split(".")[0] in LOOKUP_TOPS and self._ip(mod) is None:
                        if mod == "operator" and n in ATTRGETTERS:
                            self.ag_names.add(bound)
                            continue
                        real = REEXPORTS.get(mod, {}).get(n)
                        if real:
                            self.alias[bound] = real

    def _child(self, base: str, attr: str) -> Optional[str]:
        """The module that ``base.attr`` holds, when ``base`` is a known module."""
        if _is_local_name(base, self.local):
            c = f"{base}.{attr}"
            if c in self.local:
                return c
            r = self.exports.get(base, {}).get(attr)
            if r:
                return r
            if base not in self.exports and attr in ALLOWED_TOPS and attr not in RESTRICTED_MODNAMES:
                return attr
            return None
        if attr.startswith("_"):
            return None   # private names are rejected where they are used; don't cascade
        return REEXPORTS.get(base, {}).get(attr)

    def resolve(self, node: ast.AST) -> Optional[str]:
        """Qualified module name an expression evaluates to, if statically known (memoised)."""
        k = id(node)
        if k in self.memo:
            return self.memo[k]
        r: Optional[str] = None
        if isinstance(node, ast.Name):
            r = self.alias.get(node.id)
        elif isinstance(node, ast.Attribute):
            base = self.resolve(node.value)
            if base is not None:
                r = self._child(base, node.attr)
        self.memo[k] = r
        return r

    def _member_check(self, base: str, attr: str) -> Optional[Problem]:
        if _is_local_name(base, self.local):
            child = self._child(base, attr)
            if child and not _is_local_name(child, self.local):
                return self._ip(child)
            return None
        return _member_problem(base, attr, self.local, self.extra)

    # -- imports
    def visit_Import(self, node: ast.Import) -> None:
        for a in node.names:
            if self._is_local(a.name):
                continue
            p = self._ip(a.name)
            if p:
                self.add_problem(p, node.lineno)
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        mod = self._abs(node.module or "", node.level)
        local = self._is_local(mod, node.level)
        if not local:
            p = self._ip(mod)
            if p:
                self.add_problem(p, node.lineno)
        for a in node.names:
            name = a.name
            if _is_dunder(name) and name not in ALLOWED_DUNDERS:
                self.add("DUNDER_ACCESS", node.lineno, f"`{name}` is an internal Python name and can't be imported.",
                         "Import only normal public names.")
                continue
            if name == "*":
                if not local and mod in STAR_RESTRICTED:
                    self.add("RESTRICTED_ATTR", node.lineno,
                             f"`from {mod} import *` isn't allowed - it would pull in names that are switched off.",
                             f"Import the names you need explicitly, e.g. `from {mod} import ...`.")
                continue
            if local:
                child = self._child(mod, name) if mod else None
                if child and not _is_local_name(child, self.local):
                    p = self._ip(child)
                    if p:
                        self.add_problem(p, node.lineno)
                elif name in RESTRICTED_MODNAMES:
                    self.add("RESTRICTED_ATTR", node.lineno,
                             f"Importing `{name}` through another file isn't allowed.",
                             "Import what you need directly from the allowed modules.")
                continue
            if self._ip(mod) is not None:
                continue
            if mod.split(".")[0] in LOOKUP_TOPS:
                if mod == "operator" and name in ATTRGETTERS:
                    continue  # checked where it is called
                mp = _member_problem(mod, name, self.local, self.extra)
                if mp:
                    self.add_problem(mp, node.lineno)
        self.generic_visit(node)

    # -- names
    def visit_Name(self, node: ast.Name) -> None:
        n = node.id
        if isinstance(node.ctx, ast.Load) and n in self.alias and id(node) not in self.ok_values:
            self._module_as_value(self.alias[n], node.lineno)
        if n in BANNED_BUILTINS:
            self.add("BANNED_BUILTIN", node.lineno, f"`{n}` isn't allowed in submissions.",
                     "Take the input you need from the arguments of choose_move, and return a move instead of "
                     "running code or reading files.")
        elif n in DYN_NAMES:
            if id(node) not in self.approved:
                self.add("DYNAMIC_ATTR", node.lineno,
                         f"`{n}` can only be called directly with a plain-text attribute name, e.g. {n}(x, 'name').",
                         "Write the attribute directly (x.name) or call it with a literal string.")
        elif n in self.ag_names and id(node) not in self.approved:
            self._attrgetter_bare(node.lineno, n)
        elif _is_dunder(n) and n not in ALLOWED_DUNDERS:
            if isinstance(node.ctx, ast.Store) and self.func_depth == 0 and n in STORE_DUNDERS:
                pass
            else:
                self.add("DUNDER_ACCESS", node.lineno, f"`{n}` is an internal Python name and isn't allowed.",
                         "Use normal names. Only __init__, __name__, __class__, __doc__ and the comparison/"
                         "iteration methods are allowed.")
        self.generic_visit(node)

    def _module_as_value(self, mod: str, line: int) -> None:
        if self._ip(mod) is None:
            self.add("MODULE_AS_VALUE", line,
                     f"The module `{mod}` can't be used as a value (assigned, passed around or returned).",
                     f"Use it only directly, like `{mod.split('.')[-1]}.something`, or import the names you need "
                     "with `from ... import ...`.")

    def _attrgetter_bare(self, line: int, what: str) -> None:
        self.add("RESTRICTED_ATTR", line,
                 f"`{what}` can only be called directly with plain attribute names written as strings, "
                 f"e.g. operator.attrgetter('score').",
                 "Call it right away with string literals, or use a lambda instead.")

    def visit_Attribute(self, node: ast.Attribute) -> None:
        a = node.attr
        self.ok_values.add(id(node.value))
        base = self.resolve(node.value)
        if _is_dunder(a) and a not in ALLOWED_DUNDERS:
            self.add("DUNDER_ACCESS", node.lineno, f"`.{a}` is an internal Python attribute and isn't allowed.",
                     "Use normal attributes. Only __init__, __name__, __class__, __doc__ and the comparison/"
                     "iteration methods are allowed.")
        if a in FRAME_NAMES:
            self.add("FRAME_ACCESS", node.lineno,
                     f"`.{a}` is frame or traceback inspection, which isn't allowed.",
                     "Use a different attribute name if it's your own.")
        if base is not None:
            mp = self._member_check(base, a)
            if mp:
                self.add_problem(mp, node.lineno)
            if base == "operator" and a in ATTRGETTERS and id(node) not in self.approved:
                self._attrgetter_bare(node.lineno, f"operator.{a}")
        elif a in RESTRICTED_MODNAMES:
            self.add("RESTRICTED_ATTR", node.lineno,
                     f"Reaching `{a}` through another module or object isn't allowed.",
                     "Import what you need directly (for paths: `import os.path`).")
        if isinstance(node.ctx, ast.Load) and id(node) not in self.ok_values:
            r = self.resolve(node)
            if r is not None:
                self._module_as_value(r, node.lineno)
        self.generic_visit(node)

    def visit_Constant(self, node: ast.Constant) -> None:
        v = node.value
        if isinstance(v, bytes):
            v = v.decode("latin-1")
        if isinstance(v, str):
            if (DUNDER_STRING_RE.fullmatch(v) and v != "__main__") or DUNDER_DOTTED_RE.search(v):
                self.add("DUNDER_STRING", node.lineno,
                         "Text that looks like an internal Python name isn't allowed.",
                         "Remove the double-underscore name from the string.")

    def visit_MatchClass(self, node: ast.MatchClass) -> None:
        for a in node.kwd_attrs:
            if _is_dunder(a) and a not in ALLOWED_DUNDERS:
                self.add("DUNDER_ACCESS", node.lineno, f"`{a}` is an internal Python attribute and isn't allowed.",
                         "Match on normal attributes only.")
            elif a in FRAME_NAMES:
                self.add("FRAME_ACCESS", node.lineno, f"`{a}` is frame inspection, which isn't allowed.",
                         "Use a different attribute name if it's your own.")
            elif a.startswith("_") and not _is_dunder(a):
                self.add("RESTRICTED_ATTR", node.lineno, f"Matching on the private attribute `{a}` isn't allowed.",
                         "Match on public attributes only.")
        self.generic_visit(node)

    # -- scopes and annotations
    def _scoped(self, node: ast.AST) -> None:
        self.func_depth += 1
        try:
            self.generic_visit(node)
        finally:
            self.func_depth -= 1

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._check_annotation(node.returns)
        self._scoped(node)

    visit_AsyncFunctionDef = visit_FunctionDef  # type: ignore[assignment]

    def visit_Lambda(self, node: ast.Lambda) -> None:
        self._scoped(node)

    def visit_arg(self, node: ast.arg) -> None:
        self._check_annotation(node.annotation)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self._check_annotation(node.annotation)
        self.generic_visit(node)

    def _check_annotation(self, ann: Optional[ast.expr]) -> None:
        if ann is not None and not self._shape(ann, False):
            self.add("BAD_ANNOTATION", getattr(ann, "lineno", 0),
                     "Annotations (the `: type` parts) may only be plain type expressions such as `int`, "
                     "`list[int]` or `Optional[chess.Move]`.",
                     "Use a simple type name, or remove the annotation.")

    def _shape(self, n: ast.AST, in_sub: bool) -> bool:
        if isinstance(n, ast.Name):
            return True
        if isinstance(n, ast.Attribute):
            return self._shape(n.value, False)
        if isinstance(n, ast.Subscript):
            a = self._shape(n.value, False)
            b = self._shape(n.slice, True)
            return a and b
        if isinstance(n, (ast.Tuple, ast.List)):
            oks = [self._shape(e, True) for e in n.elts]
            return in_sub and all(oks)
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.BitOr):
            a = self._shape(n.left, in_sub)
            b = self._shape(n.right, in_sub)
            return a and b
        if isinstance(n, ast.Constant):
            if n.value is None or n.value is Ellipsis:
                return True
            if isinstance(n.value, str):
                return self._string_annotation(n)
        return False

    def _string_annotation(self, n: ast.Constant) -> bool:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                t = ast.parse(n.value, mode="eval")
        except Exception:
            return False
        ast.increment_lineno(t, n.lineno - 1)
        self.keep.append(t)
        ok = self._shape(t.body, False)
        self.visit(t)   # the parsed text goes through the whole checker too
        return ok

    # -- calls
    def _is_attrgetter_func(self, f: ast.AST) -> Optional[str]:
        if isinstance(f, ast.Name) and f.id in self.ag_names:
            return f.id
        if isinstance(f, ast.Attribute) and f.attr in ATTRGETTERS and self.resolve(f.value) == "operator":
            return f"operator.{f.attr}"
        return None

    @staticmethod
    def _literal_name(n: ast.AST) -> Optional[str]:
        if isinstance(n, ast.Constant) and isinstance(n.value, str):
            return n.value
        return None

    def visit_Call(self, node: ast.Call) -> None:
        f = node.func
        if isinstance(f, ast.Name) and f.id in DYN_NAMES:
            self.approved.add(id(f))
            args = node.args
            lit = self._literal_name(args[1]) if len(args) >= 2 and not any(
                isinstance(x, ast.Starred) for x in args) else None
            if lit is None or _is_dunder(lit):
                self.add("DYNAMIC_ATTR", node.lineno,
                         f"`{f.id}` must be called with a plain, non-internal attribute name as the 2nd argument.",
                         "Write the attribute directly (x.name) or pass a simple string literal.")
            else:
                # getattr(X, "lit") is checked exactly like X.lit
                self.ok_values.add(id(args[0]))
                if lit in FRAME_NAMES:
                    self.add("FRAME_ACCESS", node.lineno, f"`{lit}` is frame inspection, which isn't allowed.",
                             "Use a different attribute name if it's your own.")
                base = self.resolve(args[0])
                if base is not None:
                    mp = self._member_check(base, lit)
                    if mp:
                        self.add_problem(mp, node.lineno)
        else:
            what = self._is_attrgetter_func(f)
            if what is not None:
                self.approved.add(id(f))
                short = what.rsplit(".", 1)[-1]
                names = list(node.args) if short == "attrgetter" else list(node.args[:1])
                ok = bool(names) and not any(isinstance(x, ast.Starred) for x in node.args)
                if short == "attrgetter" and node.keywords:
                    ok = False
                for n in names:
                    lit = self._literal_name(n)
                    if lit is None:
                        ok = False
                        continue
                    for part in lit.split("."):
                        if part in FRAME_NAMES:
                            self.add("FRAME_ACCESS", node.lineno,
                                     f"`{part}` is frame inspection, which isn't allowed.",
                                     "Use a different attribute name if it's your own.")
                        elif part == "" or part.startswith("_"):
                            ok = False
                if not ok:
                    self.add("RESTRICTED_ATTR", node.lineno,
                             f"`{what}` only works with plain, public attribute names written as strings.",
                             "Pass string literals like 'score' (no leading underscore), or use a lambda.")
        self.generic_visit(node)


# --------------------------------------------------------------------------- check_source

def _cookie_findings(source: bytes, relpath: str) -> list[Finding]:
    out = []
    if source.startswith(b"\xef\xbb\xbf"):
        source = source[3:]
    lines = re.split(rb"\r\n|\r|\n", source, maxsplit=2)[:2]
    for i, raw in enumerate(lines, start=1):
        m = COOKIE_RE.match(raw.decode("latin-1"))
        if m:
            enc = m.group(1).lower().replace("_", "-")
            if enc not in ("utf-8", "utf8"):
                out.append(Finding("BAD_ENCODING_COOKIE", relpath, i,
                                   f"The encoding comment says `{m.group(1)}`, but files must be UTF-8.",
                                   "Delete the `# coding:` comment, or change it to `# coding: utf-8`."))
    return out


def _parse(text: str, relpath: str) -> ast.AST:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return ast.parse(text, filename=relpath)


def check_source(source: bytes, relpath: str, local_modules: set[str],
                 extra_allowed: Iterable[str] = (),
                 module_exports: Optional[dict[str, dict[str, str]]] = None) -> list[Finding]:
    extra = tuple(extra_allowed)
    findings: list[Finding] = _cookie_findings(source, relpath)
    try:
        text = source.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        line = source.count(b"\n", 0, e.start) + 1
        findings.append(Finding("NOT_UTF8", relpath, 0,
                                f"This file isn't valid UTF-8 text (problem near line {line}).",
                                "Re-save the file as UTF-8 in your editor."))
        return _finish(findings)
    try:
        tree = _parse(text, relpath)
    except SyntaxError as e:
        findings.append(Finding("SYNTAX_ERROR", relpath, e.lineno or 0,
                                f"Python can't read this file: {e.msg}.",
                                "Fix the syntax error, then run the check again."))
        return _finish(findings)
    except (RecursionError, MemoryError, ValueError) as e:
        findings.append(Finding("SYNTAX_ERROR", relpath, 0, f"Python can't read this file ({type(e).__name__}).",
                                "Simplify deeply nested expressions."))
        return _finish(findings)
    try:
        checker = _Checker(tree, relpath, set(local_modules), extra, module_exports or {})
        checker.visit(tree)
        findings.extend(checker.findings)
    except RecursionError:
        findings.append(Finding("SYNTAX_ERROR", relpath, 0,
                                "This file is nested too deeply to check.",
                                "Split very long or deeply nested expressions into steps."))
    return _finish(findings)


def _finish(findings: list[Finding]) -> list[Finding]:
    uniq = {(f.path, f.line, f.rule, f.message): f for f in findings}
    return sorted(uniq.values(), key=lambda f: (f.path, f.line, f.rule))


# --------------------------------------------------------------------------- check_submission

def _build_exports(trees: dict[str, tuple[str, ast.AST]], local: set[str],
                   extra: tuple[str, ...]) -> dict[str, dict[str, str]]:
    """Per team module: names bound to modules by its imports (iterated so re-exports chain)."""
    exports: dict[str, dict[str, str]] = {m: {} for m in trees}
    for _ in range(6):
        changed = False
        for mod, (rel, tree) in trees.items():
            try:
                alias = _Checker(tree, rel, local, extra, exports).alias
            except RecursionError:
                continue
            if alias != exports[mod]:
                exports[mod] = dict(alias)
                changed = True
        if not changed:
            break
    return exports


def check_submission(root: str | Path, extra_allowed: Iterable[str] = (),
                     max_total_bytes: int = 1_048_576, max_files: int = 50) -> list[Finding]:
    root = Path(root)
    extra = tuple(extra_allowed)
    out: list[Finding] = []

    def add(rule: str, path: str, message: str, hint: str, line: int = 0) -> None:
        out.append(Finding(rule, path, line, message, hint))

    if not root.is_dir():
        add("NO_BOT_PY", ".", f"The submission folder `{root}` doesn't exist.", "Check the folder path.")
        return _finish(out)

    py_files: list[tuple[str, Path, int]] = []   # (rel, abs, size) regular .py files
    top_dirs_with_py: set[str] = set()
    file_count = 0
    total = 0
    has_bot = False
    local_modules: set[str] = set()
    modnames: dict[str, str] = {}                # rel path -> dotted module name

    stack: list[tuple[Path, str]] = [(root, "")]
    while stack:
        d, prefix = stack.pop()
        try:
            entries = sorted(os.scandir(d), key=lambda e: e.name)
        except OSError:
            continue
        for e in entries:
            rel = prefix + e.name
            if not FILENAME_RE.match(e.name):
                add("BAD_FILENAME", rel, f"`{e.name}` isn't a valid file or folder name.",
                    "Use only letters, digits and underscores, and don't start with a digit "
                    "(e.g. `my_helper.py`, not `my-helper.py`).")
            if e.is_symlink():
                add("SYMLINK", rel, f"`{rel}` is a symbolic link, which isn't allowed.",
                    "Replace the link with a real copy of the file or folder.")
                if not e.is_dir(follow_symlinks=True):
                    file_count += 1
                if rel == "bot.py":
                    has_bot = True
                continue
            if e.is_dir(follow_symlinks=False):
                if e.name == "__pycache__":
                    add("NON_PY_FILE", rel, "`__pycache__` is Python's compiled cache and can't be submitted.",
                        "Delete the `__pycache__` folder before submitting.")
                stack.append((Path(e.path), rel + "/"))
                continue
            file_count += 1
            try:
                size = e.stat(follow_symlinks=False).st_size
            except OSError:
                size = 0
            total += size
            if not e.name.endswith(".py"):
                add("NON_PY_FILE", rel, f"`{rel}` isn't a .py file; only Python files can be submitted.",
                    "Remove it, or put its data inside a .py file (e.g. a dict).")
                continue
            if rel == "bot.py":
                has_bot = True
            py_files.append((rel, Path(e.path), size))
            parts = rel[:-3].split("/")
            if parts[-1] == "__init__":
                parts = parts[:-1]
            for i in range(1, len(parts) + 1):
                local_modules.add(".".join(parts[:i]))
            if parts:
                modnames[rel] = ".".join(parts)
            if len(rel.split("/")) == 1:
                stem = e.name[:-3]
                if stem in RESERVED_MODULE_NAMES:
                    add("SHADOWS_MODULE", rel, f"`{e.name}` has the same name as the `{stem}` module, "
                        "so `import " + stem + "` would load your file instead.",
                        f"Rename the file (e.g. `my_{stem}.py`).")
            else:
                top_dirs_with_py.add(rel.split("/")[0])

    for d in sorted(top_dirs_with_py):
        if d in RESERVED_MODULE_NAMES:
            add("SHADOWS_MODULE", d, f"The folder `{d}` has the same name as the `{d}` module, "
                "so `import " + d + "` would load your folder instead.",
                f"Rename the folder (e.g. `my_{d}`).")

    if not has_bot:
        add("NO_BOT_PY", "bot.py", "There's no `bot.py` at the top of the submission.",
            "Put your bot in a file called bot.py in the root folder.")
    if total > max_total_bytes:
        add("TOO_LARGE", ".", f"The submission is {total} bytes; the limit is {max_total_bytes}.",
            "Remove big data tables or unused files.")
    if file_count > max_files:
        add("TOO_MANY_FILES", ".", f"The submission has {file_count} files; the limit is {max_files}.",
            "Merge or delete files you don't need.")

    if total <= max_total_bytes:
        datas: dict[str, bytes] = {}
        trees: dict[str, tuple[str, ast.AST]] = {}
        for rel, p, _size in py_files:
            try:
                data = p.read_bytes()
            except OSError:
                continue
            datas[rel] = data
            if rel in modnames:
                try:
                    trees[modnames[rel]] = (rel, _parse(data.decode("utf-8-sig"), rel))
                except Exception:
                    pass
        exports = _build_exports(trees, local_modules, extra)
        for rel, data in datas.items():
            out.extend(check_source(data, rel, local_modules, extra, module_exports=exports))
    return _finish(out)
