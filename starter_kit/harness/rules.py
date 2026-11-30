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
TYPING_BAD = frozenset({"get_type_hints", "get_args", "get_origin", "ForwardRef", "evaluate_forward_ref"})
FUNCTOOLS_BAD = frozenset({"singledispatch", "singledispatchmethod"})
EVAL_NAMES = frozenset({"_evaluate", "_eval_type", "_eval", "evaluate_forward_ref"})
STRING_BAD = frozenset({"Formatter"})
# Module names that must never be reachable as an attribute of something unknown.
RESTRICTED_MODNAMES = frozenset({"os", "sys", "typing", "operator"})
STAR_RESTRICTED = frozenset({"sys", "typing", "operator", "string", "chess", "chess.pgn", "functools"})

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
    if mod == "functools" and attr in FUNCTOOLS_BAD:
        return ("RESTRICTED_ATTR", f"`functools.{attr}` isn't allowed - it evaluates annotations as code.",
                "singledispatch evaluates annotations; use if/isinstance instead.")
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

class _Scope:
    __slots__ = ("kind", "parent", "bound", "lines", "globals", "nonlocals", "nones")

    def __init__(self, kind: str, parent: Optional["_Scope"]):
        self.kind = kind                                   # module | function | class | comp
        self.parent = parent
        self.bound: dict[str, list[Optional[str]]] = {}    # name -> module names (None = something else)
        self.lines: dict[str, list[int]] = {}
        self.globals: set[str] = set()
        self.nonlocals: set[str] = set()
        self.nones: list[tuple[str, int]] = []             # `name = None` assignments


def _abs_name(relpath: str, mod: str, level: int) -> str:
    """Absolute dotted module name for ``from <level dots><mod> import ...`` inside ``relpath``."""
    if level == 0:
        return mod
    parts = relpath.split("/")[:-1]
    up = level - 1
    if up > len(parts):
        return mod
    base = parts[:len(parts) - up]
    return ".".join(base + ([mod] if mod else []))


_COMP_NODES = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


class _Checker(ast.NodeVisitor):
    def __init__(self, tree: ast.AST, relpath: str, local_modules: set[str], extra: tuple[str, ...],
                 exports: dict[str, dict[str, str]]):
        self.path = relpath
        self.local = local_modules
        self.extra = extra
        self.exports = exports
        self.findings: list[Finding] = []
        self.ag_names: set[str] = set()        # names bound to operator.attrgetter/methodcaller
        self.approved: set[int] = set()
        self.ok_values: set[int] = set()       # nodes allowed to be a module (value of an attribute)
        self.memo: dict[int, tuple[str, ...]] = {}
        self.keep: list[ast.AST] = []          # keeps parsed string annotations alive (ids are used as keys)
        self.root = _Scope("module", None)
        self.cur = self.root
        self.scope_of: dict[int, _Scope] = {}
        self.name_scope: dict[int, _Scope] = {}
        self.parsed: dict[int, ast.AST] = {}   # string annotations parsed during the scan
        self._scan(tree, self.root)
        self._settle_nones()
        self._ambiguity()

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
        return _abs_name(self.path, mod, level)

    # -- scope analysis (static, never executes anything)
    def _target(self, scope: _Scope, name: str) -> _Scope:
        if name in scope.globals:
            return self.root
        if name in scope.nonlocals:
            p = scope.parent
            while p is not None and p.kind != "function":
                p = p.parent
            return p or scope
        return scope

    def _bind(self, scope: _Scope, name: str, mod: Optional[str], line: int) -> None:
        target = self._target(scope, name)
        target.bound.setdefault(name, []).append(mod)
        target.lines.setdefault(name, []).append(line)

    def _lookup_scopes(self, scope: _Scope, name: str) -> list[Optional[str]]:
        cur: Optional[_Scope] = scope
        first = True
        if scope.kind == "class" and name in scope.bound:
            # a class body reads the enclosing binding until the name is assigned (LOAD_NAME falls
            # back to globals), so the enclosing candidates count too
            outer = scope.parent
            while outer is not None and outer.kind == "class":
                outer = outer.parent
            return scope.bound[name] + (self._lookup_scopes(outer, name) if outer is not None else [])
        while cur is not None:
            if cur.kind == "class" and not first:
                cur = cur.parent
                continue
            if name in cur.globals:
                return self.root.bound.get(name, [])
            if name in cur.nonlocals:
                first = False
                cur = cur.parent
                continue
            if name in cur.bound:
                return cur.bound[name]
            first = False
            cur = cur.parent
        return []

    def _modules_of(self, node: ast.Name) -> tuple[str, ...]:
        scope = self.name_scope.get(id(node), self.root)
        return tuple(dict.fromkeys(m for m in self._lookup_scopes(scope, node.id) if m))

    def _import_binding(self, a: ast.alias) -> Optional[str]:
        top = a.name.split(".")[0]
        if a.asname:
            ok = self._is_local(a.name) or (top in LOOKUP_TOPS and self._ip(a.name) is None)                 or _extra_ok(a.name, self.extra)
            return a.name if ok else None
        # `import x.y` binds the top-level module x (a bad submodule is reported at the import)
        ok = self._is_local(a.name) or top in LOOKUP_TOPS or _extra_ok(top, self.extra)
        if top == "os" and self._ip(a.name) is not None:
            ok = False
        return top if ok else None

    def _from_binding(self, mod: str, n: str, local: bool) -> Optional[str]:
        if local:
            child = f"{mod}.{n}" if mod else n
            if child in self.local:
                return child
            r = self.exports.get(mod, {}).get(n)
            if r:
                return r
            if mod not in self.exports and n in ALLOWED_TOPS and n not in RESTRICTED_MODNAMES:
                return n   # no export info: assume a re-exported stdlib module
            return None
        if mod.split(".")[0] in LOOKUP_TOPS and self._ip(mod) is None:
            return REEXPORTS.get(mod, {}).get(n)
        return None

    def _pre_annotation(self, ann: Optional[ast.AST], scope: _Scope) -> None:
        """Parse string annotations now so their names get scopes."""
        if ann is None:
            return
        for c in ast.walk(ann):
            if isinstance(c, ast.Constant) and isinstance(c.value, str) and id(c) not in self.parsed:
                try:
                    with warnings.catch_warnings():
                        warnings.simplefilter("ignore")
                        t = ast.parse(c.value, mode="eval")
                except Exception:
                    continue
                ast.increment_lineno(t, c.lineno - 1)
                self.keep.append(t)
                self.parsed[id(c)] = t
                self._scan(t, scope)

    def _scan_args(self, args: ast.arguments, scope: _Scope, fs: _Scope) -> None:
        for d in args.defaults + [d for d in args.kw_defaults if d is not None]:
            self._scan(d, scope)
        allargs = args.posonlyargs + args.args + args.kwonlyargs
        if args.vararg:
            allargs.append(args.vararg)
        if args.kwarg:
            allargs.append(args.kwarg)
        for a in allargs:
            self._pre_annotation(a.annotation, scope)
            if a.annotation is not None:
                self._scan(a.annotation, scope)
            self._bind(fs, a.arg, None, getattr(a, "lineno", 0))

    def _scan(self, node: ast.AST, scope: _Scope) -> None:
        if isinstance(node, ast.Name):
            self.name_scope[id(node)] = scope
            if not isinstance(node.ctx, ast.Load):
                self._bind(scope, node.id, None, node.lineno)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            self._bind(scope, node.name, None, node.lineno)
            for d in node.decorator_list:
                self._scan(d, scope)
            fs = _Scope("function", scope)
            self.scope_of[id(node)] = fs
            self._scan_args(node.args, scope, fs)
            self._pre_annotation(node.returns, scope)
            if node.returns is not None:
                self._scan(node.returns, scope)
            for st in node.body:
                self._scan(st, fs)
        elif isinstance(node, ast.Lambda):
            fs = _Scope("function", scope)
            self.scope_of[id(node)] = fs
            self._scan_args(node.args, scope, fs)
            self._scan(node.body, fs)
        elif isinstance(node, ast.ClassDef):
            self._bind(scope, node.name, None, node.lineno)
            for d in node.decorator_list + node.bases + [k.value for k in node.keywords]:
                self._scan(d, scope)
            cs = _Scope("class", scope)
            self.scope_of[id(node)] = cs
            for st in node.body:
                self._scan(st, cs)
        elif isinstance(node, _COMP_NODES):
            cs = _Scope("comp", scope)
            self.scope_of[id(node)] = cs
            for i, g in enumerate(node.generators):
                self._scan(g.iter, scope if i == 0 else cs)
                self._scan(g.target, cs)
                for cond in g.ifs:
                    self._scan(cond, cs)
            if isinstance(node, ast.DictComp):
                self._scan(node.key, cs)
                self._scan(node.value, cs)
            else:
                self._scan(node.elt, cs)
        elif isinstance(node, ast.NamedExpr):
            self._scan(node.value, scope)
            t = scope
            while t.kind == "comp" and t.parent is not None:
                t = t.parent
            self.name_scope[id(node.target)] = t
            self._bind(t, node.target.id, None, node.lineno)
        elif isinstance(node, ast.Import):
            for a in node.names:
                self._bind(scope, a.asname or a.name.split(".")[0], self._import_binding(a), node.lineno)
        elif isinstance(node, ast.ImportFrom):
            mod = self._abs(node.module or "", node.level)
            local = self._is_local(mod, node.level)
            for a in node.names:
                if a.name == "*":
                    if local:
                        for n, m in self.exports.get(mod, {}).items():   # every name, `_x` and __all__ too
                            self._bind(scope, n, m, node.lineno)
                    continue
                bound = a.asname or a.name
                if not local and mod == "operator" and a.name in ATTRGETTERS:
                    self.ag_names.add(bound)
                self._bind(scope, bound, self._from_binding(mod, a.name, local), node.lineno)
        elif isinstance(node, ast.Global):
            scope.globals.update(node.names)
        elif isinstance(node, ast.Nonlocal):
            scope.nonlocals.update(node.names)
        elif isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and node.value.value is None \
                and all(isinstance(t, ast.Name) for t in node.targets):
            # `chess = None` (the try/except ImportError idiom) does not rebind to something else
            for t in node.targets:
                self.name_scope[id(t)] = scope
                scope.nones.append((t.id, node.lineno))
            self._scan(node.value, scope)
        elif isinstance(node, ast.ExceptHandler):
            if node.name:
                self._bind(scope, node.name, None, node.lineno)
            for c in ast.iter_child_nodes(node):
                self._scan(c, scope)
        elif isinstance(node, (ast.MatchAs, ast.MatchStar)):
            if node.name:
                self._bind(scope, node.name, None, getattr(node, "lineno", 0))
            for c in ast.iter_child_nodes(node):
                self._scan(c, scope)
        elif isinstance(node, ast.MatchMapping):
            if node.rest:
                self._bind(scope, node.rest, None, node.lineno)
            for c in ast.iter_child_nodes(node):
                self._scan(c, scope)
        elif isinstance(node, ast.AnnAssign):
            self._pre_annotation(node.annotation, scope)
            for c in ast.iter_child_nodes(node):
                self._scan(c, scope)
        else:
            for c in ast.iter_child_nodes(node):
                self._scan(c, scope)

    def _settle_nones(self) -> None:
        """`name = None` is not a rebinding only when the same scope also imports that name."""
        for sc in [self.root] + list(self.scope_of.values()):
            for name, line in sc.nones:
                t = self._target(sc, name)
                if not any(t.bound.get(name, [])):
                    self._bind(sc, name, None, line)

    def _ambiguity(self) -> None:
        scopes = [self.root] + list(self.scope_of.values())
        for sc in scopes:
            for name, binds in sc.bound.items():
                mods = [m for m in binds if m]
                if not mods:
                    continue
                ref = mods[0]
                for m, line in zip(binds, sc.lines[name]):
                    if m != ref:
                        self.add("AMBIGUOUS_MODULE_NAME", line,
                                 f"The name `{name}` is used for a module and for something else in the same place.",
                                 "Rename the variable so it doesn't clash with the imported module.")
                        break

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

    def resolve_all(self, node: ast.AST) -> tuple[str, ...]:
        """Qualified module names an expression may evaluate to (memoised, static)."""
        k = id(node)
        if k in self.memo:
            return self.memo[k]
        r: tuple[str, ...] = ()
        if isinstance(node, ast.Name):
            r = self._modules_of(node)
        elif isinstance(node, ast.Attribute):
            r = tuple(dict.fromkeys(c for b in self.resolve_all(node.value)
                                    if (c := self._child(b, node.attr))))
        elif isinstance(node, ast.Call):
            lit = self._getattr_literal(node)
            if lit is not None:
                r = tuple(dict.fromkeys(c for b in self.resolve_all(node.args[0])
                                        if (c := self._child(b, lit))))
        self.memo[k] = r
        return r

    def _getattr_literal(self, node: ast.Call) -> Optional[str]:
        f = node.func
        if isinstance(f, ast.Name) and f.id == "getattr" and len(node.args) >= 2 \
                and not any(isinstance(x, ast.Starred) for x in node.args):
            lit = self._literal_name(node.args[1])
            if lit is not None and not _is_dunder(lit):
                return lit
        return None

    def _member_check(self, base: str, attr: str) -> Optional[Problem]:
        if _is_local_name(base, self.local):
            child = self._child(base, attr)
            if child and not _is_local_name(child, self.local):
                return self._ip(child)
            return None
        return _member_problem(base, attr, self.local, self.extra)

    def _enter(self, node: ast.AST) -> None:
        prev = self.cur
        self.cur = self.scope_of.get(id(node), prev)
        try:
            self.generic_visit(node)
        finally:
            self.cur = prev

    # -- imports
    def _class_import(self, node: ast.AST) -> None:
        if self.cur.kind == "class":
            self.add("IMPORT_IN_CLASS", node.lineno, "Imports inside a class body aren't allowed.",
                     "Put imports at the top of the file.")

    def visit_Import(self, node: ast.Import) -> None:
        self._class_import(node)
        for a in node.names:
            if self._is_local(a.name):
                continue
            p = self._ip(a.name)
            if p:
                self.add_problem(p, node.lineno)
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        self._class_import(node)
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
                    hint = ("Use `import chess` and write `chess.Board`." if mod.startswith("chess")
                            else f"Import the names you need explicitly, e.g. `from {mod} import ...`.")
                    self.add("RESTRICTED_ATTR", node.lineno,
                             f"`from {mod} import *` isn't allowed - it would pull in names that are switched off.",
                             hint)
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
        if isinstance(node.ctx, ast.Load) and id(node) not in self.ok_values:
            for m in self._modules_of(node):
                self._module_as_value(m, node.lineno)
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
            if isinstance(node.ctx, ast.Store) and self.cur.kind in ("module", "class") and n in STORE_DUNDERS:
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
        bases = self.resolve_all(node.value)
        if _is_dunder(a) and a not in ALLOWED_DUNDERS:
            self.add("DUNDER_ACCESS", node.lineno, f"`.{a}` is an internal Python attribute and isn't allowed.",
                     "Use normal attributes. Only __init__, __name__, __class__, __doc__ and the comparison/"
                     "iteration methods are allowed.")
        if a in FRAME_NAMES:
            self.add("FRAME_ACCESS", node.lineno,
                     f"`.{a}` is frame or traceback inspection, which isn't allowed.",
                     "Use a different attribute name if it's your own.")
        if a in EVAL_NAMES:
            self.add("RESTRICTED_ATTR", node.lineno, f"`.{a}` can evaluate text as code and isn't allowed.",
                     "Leave type hints as plain annotations.")
        if bases:
            for b in bases:
                mp = self._member_check(b, a)
                if mp:
                    self.add_problem(mp, node.lineno)
            if "operator" in bases and a in ATTRGETTERS and id(node) not in self.approved:
                self._attrgetter_bare(node.lineno, f"operator.{a}")
        elif a in RESTRICTED_MODNAMES:
            self.add("RESTRICTED_ATTR", node.lineno,
                     f"Reaching `{a}` through another module or object isn't allowed.",
                     "Import what you need directly (for paths: `import os.path`).")
        if not isinstance(node.ctx, ast.Load):
            self._tamper(bases, node.lineno)   # X.attr = ... / del X.attr on an imported module
        if isinstance(node.ctx, ast.Load) and id(node) not in self.ok_values:
            for r in self.resolve_all(node):
                self._module_as_value(r, node.lineno)
        self.generic_visit(node)

    def _tamper(self, bases: tuple[str, ...], line: int) -> None:
        """Writing to an attribute of an imported (non-team) module is never allowed."""
        for b in bases:
            if not _is_local_name(b, self.local):
                self.add("MODULE_ATTR_WRITE", line,
                         f"Changing an attribute of the imported module `{b}` isn't allowed.",
                         "Don't change attributes of imported modules. Keep your own state in your own "
                         "variables or classes.")
                return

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
            elif (a.startswith("_") and not _is_dunder(a)) or a in EVAL_NAMES:
                self.add("RESTRICTED_ATTR", node.lineno, f"Matching on the attribute `{a}` isn't allowed.",
                         "Match on public attributes only.")
        self.generic_visit(node)

    # -- scopes and annotations
    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._check_annotation(node.returns)
        self._enter(node)

    visit_AsyncFunctionDef = visit_FunctionDef  # type: ignore[assignment]

    def visit_Lambda(self, node: ast.Lambda) -> None:
        self._enter(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._enter(node)

    def visit_ListComp(self, node: ast.AST) -> None:
        self._enter(node)

    visit_SetComp = visit_DictComp = visit_GeneratorExp = visit_ListComp  # type: ignore[assignment]

    def visit_arg(self, node: ast.arg) -> None:
        self._check_annotation(node.annotation)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self._check_annotation(node.annotation)
        self.generic_visit(node)

    def _check_annotation(self, ann: Optional[ast.expr]) -> None:
        if ann is not None and not self._shape(ann, False, False):
            self.add("BAD_ANNOTATION", getattr(ann, "lineno", 0),
                     "Annotations (the `: type` parts) may only be plain type expressions such as `int`, "
                     "`list[int]` or `Optional[chess.Move]`.",
                     "Use a simple type name, or remove the annotation.")

    def _shape(self, n: ast.AST, in_sub: bool, no_parse: bool) -> bool:
        if isinstance(n, ast.Name):
            return True
        if isinstance(n, ast.Attribute):
            return self._shape(n.value, False, False)
        if isinstance(n, ast.Subscript):
            head = n.value.id if isinstance(n.value, ast.Name) else (
                n.value.attr if isinstance(n.value, ast.Attribute) else "")
            a = self._shape(n.value, False, False)
            sl = n.slice
            elts = sl.elts if isinstance(sl, ast.Tuple) else [sl]
            if head == "Literal":
                b = all([self._shape(e, True, True) for e in elts])
            elif head == "Annotated":
                b = all([self._shape(e, True, i >= 1) for i, e in enumerate(elts)])
            elif isinstance(sl, ast.Tuple):
                b = all([self._shape(e, True, no_parse) for e in elts])
            else:
                b = self._shape(sl, True, no_parse)
            return a and b
        if isinstance(n, (ast.Tuple, ast.List)):
            oks = [self._shape(e, True, no_parse) for e in n.elts]
            return in_sub and all(oks)
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.BitOr):
            a = self._shape(n.left, in_sub, no_parse)
            b = self._shape(n.right, in_sub, no_parse)
            return a and b
        if isinstance(n, ast.Constant):
            v = n.value
            if v is None or v is Ellipsis:
                return True
            if isinstance(v, str):
                return True if no_parse else self._string_annotation(n)
            if isinstance(v, (int, float, bool, bytes)):
                return in_sub
        return False

    def _string_annotation(self, n: ast.Constant) -> bool:
        t = self.parsed.get(id(n))
        if t is None:
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    t = ast.parse(n.value, mode="eval")
            except Exception:
                return False
            ast.increment_lineno(t, n.lineno - 1)
            self.keep.append(t)
        ok = self._shape(t.body, False, False)
        self.visit(t)   # the parsed text goes through the whole checker too
        return ok

    # -- calls
    def _is_attrgetter_func(self, f: ast.AST) -> Optional[str]:
        if isinstance(f, ast.Name) and f.id in self.ag_names:
            return f.id
        if isinstance(f, ast.Attribute) and f.attr in ATTRGETTERS and "operator" in self.resolve_all(f.value):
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
            if f.id in ("setattr", "delattr") and args:
                self._tamper(self.resolve_all(args[0]), node.lineno)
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
                if lit in EVAL_NAMES:
                    self.add("RESTRICTED_ATTR", node.lineno, f"`{lit}` can evaluate text as code and isn't allowed.",
                             "Leave type hints as plain annotations.")
                for b in self.resolve_all(args[0]):
                    mp = self._member_check(b, lit)
                    if mp:
                        self.add_problem(mp, node.lineno)
                if f.id == "getattr" and id(node) not in self.ok_values:
                    for r in self.resolve_all(node):
                        self._module_as_value(r, node.lineno)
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
                        elif part == "" or part.startswith("_") or part in EVAL_NAMES:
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
    """Per team module: module-level names bound to modules by its imports.

    Re-exports chain across files, so this runs to a fixed point with a worklist
    (a module is re-scanned only when a module it imports from changed).
    """
    exports: dict[str, dict[str, str]] = {m: {} for m in trees}
    dependents: dict[str, set[str]] = {m: set() for m in trees}
    for mod, (rel, tree) in trees.items():
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                targets = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = _abs_name(rel, node.module or "", node.level)
                targets = [base] + [f"{base}.{a.name}" if base else a.name for a in node.names]
            else:
                continue
            for t in targets:
                parts = t.split(".")
                for i in range(1, len(parts) + 1):
                    d = ".".join(parts[:i])
                    if d in dependents:
                        dependents[d].add(mod)
    work = list(trees)
    queued = set(work)
    steps = 0
    while work and steps < 100_000:
        steps += 1
        mod = work.pop(0)
        queued.discard(mod)
        rel, tree = trees[mod]
        try:
            root = _Checker(tree, rel, local, extra, exports).root
        except RecursionError:
            continue
        new = {n: next(m for m in b if m) for n, b in root.bound.items() if any(b)}
        if new != exports[mod]:
            exports[mod] = new
            for d in dependents[mod]:
                if d not in queued:
                    work.append(d)
                    queued.add(d)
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
