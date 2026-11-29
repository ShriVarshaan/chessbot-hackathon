"""Static submission rules: file layout checks plus an AST allowlist checker.

Shared by the participants' ``check.py`` and the arena checker, so it must not
import ``arena``. Its job is fairness and helping beginners; the sandbox
container is the real security boundary. Even so, the known bypasses are closed.
"""
from __future__ import annotations

import ast
import importlib
import os
import re
import sys
import warnings
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Iterable, Optional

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
# Top-level packages whose module objects we may inspect at check time.
LOOKUP_TOPS = ALLOWED_TOPS | {"os", "chess"}
CHESS_BANNED_SUBMODULES = frozenset({"engine", "polyglot", "syzygy", "gaviota", "svg", "variant"})
SYS_OK = frozenset({"setrecursionlimit", "getrecursionlimit", "maxsize", "getsizeof", "version_info"})
TYPING_BAD = frozenset({"get_type_hints", "ForwardRef", "evaluate_forward_ref"})
STRING_BAD = frozenset({"Formatter"})
# Module names that must never be reachable as an attribute of anything else
# (a team helper doing ``import os.path`` would otherwise re-export ``os``).
RESTRICTED_MODNAMES = frozenset({"os", "sys", "typing", "operator"})
STAR_RESTRICTED = frozenset({"sys", "typing", "operator", "string"})

BANNED_BUILTINS = frozenset({"__import__", "exec", "eval", "compile", "globals", "locals", "vars",
                             "breakpoint", "input", "memoryview", "open"})
DYN_NAMES = frozenset({"getattr", "setattr", "delattr", "hasattr"})
ATTRGETTERS = frozenset({"attrgetter", "methodcaller"})
ALLOWED_DUNDERS = frozenset({"__init__", "__name__", "__class__", "__doc__", "__len__", "__iter__",
                             "__next__", "__eq__", "__lt__", "__le__", "__gt__", "__ge__",
                             "__hash__", "__repr__", "__str__", "__file__"})
FRAME_PREFIXES = ("f_", "tb_", "gi_", "cr_", "ag_")

RESERVED_MODULE_NAMES = frozenset(sys.stdlib_module_names) | {"chess", "harness", "runner", "supervisor"}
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


def _is_dunder(name: str) -> bool:
    return len(name) > 4 and name.startswith("__") and name.endswith("__")


def _frame_attr(name: str) -> bool:
    return name.startswith(FRAME_PREFIXES)


# A problem is (rule, message, hint).
Problem = tuple[str, str, str]


def _extra_ok(mod: str, extra: Iterable[str]) -> bool:
    return any(mod == e or mod.startswith(e + ".") for e in extra)


def _import_problem(mod: str, local_modules: set[str], extra: tuple[str, ...]) -> Optional[Problem]:
    """Why importing ``mod`` (absolute dotted name) is not allowed, or None."""
    top = mod.split(".")[0]
    if top == "chess":
        if mod == "chess" or mod == "chess.pgn" or mod.startswith("chess.pgn."):
            return None
        sub = mod.split(".")[1]
        why = _BOOK_MSG.get(sub, "isn't allowed - only `chess` and `chess.pgn` can be used.")
        return ("BANNED_CHESS_MODULE", f"`{mod}` {why}",
                "Use `import chess` (and `chess.pgn` if you need game files). Everything else in "
                "python-chess is switched off.")
    if top == "os":
        if mod == "os.path" or mod.startswith("os.path."):
            return None
        return ("IMPORT_NOT_ALLOWED",
                f"`{mod}` isn't allowed - `os` can run commands and touch files.",
                "If you only need path helpers, use `import os.path` instead.")
    if top in ALLOWED_TOPS or _extra_ok(mod, extra):
        return None
    if top in local_modules and top not in RESERVED_MODULE_NAMES:
        return None
    reason = _REASONS.get(top)
    msg = f"`{mod}` isn't allowed" + (f" - it {reason}." if reason else " in submissions.")
    return ("IMPORT_NOT_ALLOWED", msg,
            "Only chess, chess.pgn, math, random, time, itertools, functools, collections, heapq, "
            "bisect, dataclasses, enum, array, copy, statistics, string, re, typing, operator, sys, "
            "os.path and your own files can be imported. Write the part you need yourself.")


def _load(qname: str, local_modules: set[str], extra: tuple[str, ...]) -> Optional[ModuleType]:
    top = qname.split(".")[0]
    if top not in LOOKUP_TOPS or top in local_modules:
        return None
    if top == "chess" and _import_problem(qname, local_modules, extra) is not None:
        return None  # never import chess.engine etc. just to look at it
    m = sys.modules.get(qname)
    if m is None:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                m = importlib.import_module(qname)
        except Exception:
            return None
    return m if isinstance(m, ModuleType) else None


def _submodule(mod: str, attr: str, local_modules: set[str], extra: tuple[str, ...]) -> Optional[ModuleType]:
    """``mod.attr`` if it is a module object (importing an allowed submodule if needed)."""
    m = _load(mod, local_modules, extra)
    if m is None:
        return None
    try:
        obj = getattr(m, attr, None)
    except Exception:
        obj = None
    if obj is None and _import_problem(f"{mod}.{attr}", local_modules, extra) is None:
        obj = _load(f"{mod}.{attr}", local_modules, extra)
    return obj if isinstance(obj, ModuleType) else None


def _member_problem(mod: str, attr: str, local_modules: set[str], extra: tuple[str, ...]) -> Optional[Problem]:
    """Why ``mod.attr`` (``mod`` is a known stdlib/chess module) is not allowed, or None."""
    if _is_dunder(attr):
        return None  # reported as DUNDER_ACCESS by the caller
    if mod == "sys" and attr not in SYS_OK:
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
                "Use `import chess` (and `chess.pgn` if you need game files).")
    if attr.startswith("_"):
        return ("RESTRICTED_ATTR", f"`{mod}.{attr}` is a private name inside the `{mod}` module and isn't allowed.",
                "Use only the public names of the module.")
    m = _load(mod, local_modules, extra)
    if m is not None:
        try:
            obj = getattr(m, attr, None)
        except Exception:
            obj = None
        if isinstance(obj, ModuleType) and f"{mod}.{attr}" != "os.path":
            real = obj.__name__
            return _import_problem(real, local_modules, extra)
    return None


# --------------------------------------------------------------------------- AST visitor

class _Checker(ast.NodeVisitor):
    def __init__(self, tree: ast.AST, relpath: str, local_modules: set[str], extra: tuple[str, ...]):
        self.path = relpath
        self.local = local_modules
        self.extra = extra
        self.findings: list[Finding] = []
        self.alias: dict[str, str] = {}        # name -> qualified stdlib/chess module
        self.local_alias: set[str] = set()      # names bound to team modules
        self.ag_names: set[str] = set()         # names bound to operator.attrgetter/methodcaller
        self.approved: set[int] = set()
        self._collect(tree)

    # -- reporting
    def add(self, rule: str, line: int, message: str, hint: str) -> None:
        self.findings.append(Finding(rule, self.path, line, message, hint))

    def add_problem(self, p: Problem, line: int) -> None:
        self.add(p[0], line, p[1], p[2])

    # -- alias collection (flow-insensitive, runs before visiting)
    def _is_local(self, mod: str, level: int) -> bool:
        return level > 0 or (mod.split(".")[0] in self.local and mod.split(".")[0] not in RESERVED_MODULE_NAMES)

    def _collect(self, tree: ast.AST) -> None:
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    top = a.name.split(".")[0]
                    if self._is_local(a.name, 0):
                        self.local_alias.add(a.asname or top)
                    elif top in LOOKUP_TOPS and _import_problem(a.name, self.local, self.extra) is None:
                        if a.asname:
                            self.alias[a.asname] = a.name
                        else:
                            self.alias[top] = top
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                for a in node.names:
                    bound = a.asname or a.name
                    if a.name == "*":
                        continue
                    if self._is_local(mod, node.level):
                        if a.name in ALLOWED_TOPS and a.name not in RESTRICTED_MODNAMES:
                            self.alias[bound] = a.name   # a team module re-exporting a stdlib module
                        else:
                            self.local_alias.add(bound)
                    elif mod.split(".")[0] in LOOKUP_TOPS and _import_problem(mod, self.local, self.extra) is None:
                        q = f"{mod}.{a.name}"
                        if mod == "operator" and a.name in ATTRGETTERS:
                            self.ag_names.add(bound)
                            continue
                        obj = _submodule(mod, a.name, self.local, self.extra)
                        if obj is not None:
                            self.alias[bound] = q if q == "os.path" else obj.__name__

    def resolve(self, node: ast.AST) -> Optional[str]:
        """Qualified module name an expression evaluates to, if statically known."""
        if isinstance(node, ast.Name):
            return self.alias.get(node.id)
        if isinstance(node, ast.Attribute):
            if isinstance(node.value, ast.Name) and node.value.id in self.local_alias \
                    and node.attr in ALLOWED_TOPS and node.attr not in RESTRICTED_MODNAMES:
                return node.attr
            base = self.resolve(node.value)
            if base and not node.attr.startswith("_"):
                q = f"{base}.{node.attr}"
                obj = _submodule(base, node.attr, self.local, self.extra)
                if obj is not None:
                    return q if q == "os.path" else obj.__name__
        return None

    # -- imports
    def visit_Import(self, node: ast.Import) -> None:
        for a in node.names:
            if self._is_local(a.name, 0):
                continue
            p = _import_problem(a.name, self.local, self.extra)
            if p:
                self.add_problem(p, node.lineno)
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        mod = node.module or ""
        local = self._is_local(mod, node.level)
        if not local:
            p = _import_problem(mod, self.local, self.extra)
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
                if name in RESTRICTED_MODNAMES:
                    self.add("RESTRICTED_ATTR", node.lineno,
                             f"Importing `{name}` through another file isn't allowed.",
                             "Import what you need directly from the allowed modules.")
                continue
            if _import_problem(mod, self.local, self.extra) is not None:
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
            self.add("DUNDER_ACCESS", node.lineno, f"`{n}` is an internal Python name and isn't allowed.",
                     "Use normal names. Only __init__, __name__, __class__, __doc__ and the comparison/"
                     "iteration methods are allowed.")
        self.generic_visit(node)

    def _attrgetter_bare(self, line: int, what: str) -> None:
        self.add("RESTRICTED_ATTR", line,
                 f"`{what}` can only be called directly with plain-text attribute names, "
                 f"e.g. operator.attrgetter('score').",
                 "Call it right away with string literals, or use a lambda instead.")

    def visit_Attribute(self, node: ast.Attribute) -> None:
        a = node.attr
        base = self.resolve(node.value)
        if _is_dunder(a) and a not in ALLOWED_DUNDERS:
            self.add("DUNDER_ACCESS", node.lineno, f"`.{a}` is an internal Python attribute and isn't allowed.",
                     "Use normal attributes. Only __init__, __name__, __class__, __doc__ and the comparison/"
                     "iteration methods are allowed.")
        if _frame_attr(a):
            self.add("FRAME_ACCESS", node.lineno,
                     f"`.{a}` looks like frame or traceback inspection, which isn't allowed.",
                     "Rename the attribute if it's your own (e.g. `fscore` instead of `f_score`).")
        if base is not None:
            mp = _member_problem(base, a, self.local, self.extra)
            if mp:
                self.add_problem(mp, node.lineno)
            if base == "operator" and a in ATTRGETTERS and id(node) not in self.approved:
                self._attrgetter_bare(node.lineno, f"operator.{a}")
        elif a in RESTRICTED_MODNAMES:
            self.add("RESTRICTED_ATTR", node.lineno,
                     f"Reaching `{a}` through another module or object isn't allowed.",
                     f"Import what you need directly (for paths: `import os.path`).")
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
            if _frame_attr(a):
                self.add("FRAME_ACCESS", node.lineno, f"`{a}` looks like frame inspection, which isn't allowed.",
                         "Rename the attribute if it's your own.")
        self.generic_visit(node)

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
            elif _frame_attr(lit):
                self.add("FRAME_ACCESS", node.lineno, f"`{lit}` looks like frame inspection, which isn't allowed.",
                         "Rename the attribute if it's your own.")
        else:
            what = self._is_attrgetter_func(f)
            if what is not None:
                self.approved.add(id(f))
                short = what.rsplit(".", 1)[-1]
                if short == "attrgetter":
                    names = list(node.args)
                else:
                    names = list(node.args[:1])
                ok = bool(names) and not node.keywords or (short == "methodcaller" and bool(names))
                for n in names:
                    lit = self._literal_name(n)
                    if lit is None or any(_is_dunder(p) for p in lit.split(".")):
                        ok = False
                if any(isinstance(x, ast.Starred) for x in node.args):
                    ok = False
                if not ok:
                    self.add("RESTRICTED_ATTR", node.lineno,
                             f"`{what}` only works with plain, non-internal attribute names written as strings.",
                             "Pass string literals like 'score', or use a lambda.")
        self.generic_visit(node)


# --------------------------------------------------------------------------- check_source

def _cookie_findings(source: bytes, relpath: str) -> list[Finding]:
    out = []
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


def check_source(source: bytes, relpath: str, local_modules: set[str],
                 extra_allowed: Iterable[str] = ()) -> list[Finding]:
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
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(text, filename=relpath)
    except SyntaxError as e:
        findings.append(Finding("SYNTAX_ERROR", relpath, e.lineno or 0,
                                f"Python can't read this file: {e.msg}.",
                                "Fix the syntax error, then run the check again."))
        return _finish(findings)
    except (RecursionError, MemoryError, ValueError) as e:
        findings.append(Finding("SYNTAX_ERROR", relpath, 0, f"Python can't read this file ({type(e).__name__}).",
                                "Simplify deeply nested expressions."))
        return _finish(findings)
    checker = _Checker(tree, relpath, set(local_modules), extra)
    try:
        checker.visit(tree)
    except RecursionError:
        checker.findings.append(Finding("SYNTAX_ERROR", relpath, 0,
                                        "This file is nested too deeply to check.",
                                        "Split very long or deeply nested expressions into steps."))
    findings.extend(checker.findings)
    return _finish(findings)


def _finish(findings: list[Finding]) -> list[Finding]:
    uniq = {(f.path, f.line, f.rule, f.message): f for f in findings}
    return sorted(uniq.values(), key=lambda f: (f.path, f.line, f.rule))


# --------------------------------------------------------------------------- check_submission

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
        for rel, p, _size in py_files:
            try:
                data = p.read_bytes()
            except OSError:
                continue
            out.extend(check_source(data, rel, local_modules, extra))
    return _finish(out)
