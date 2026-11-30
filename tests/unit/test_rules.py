"""Tests for harness.rules (static submission checker)."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from harness import rules
from harness.rules import Finding, check_source, check_submission

CORPUS = Path(__file__).resolve().parent.parent / "rules_corpus"
SAMPLES = sorted(p for p in CORPUS.iterdir() if p.is_dir())


def _expect(sample: Path) -> set[str]:
    lines = {ln.strip() for ln in (sample / "EXPECT").read_text().splitlines() if ln.strip()}
    return set() if lines == {"OK"} else lines


def test_corpus_size_and_mix():
    assert len(SAMPLES) >= 60
    ok = [s for s in SAMPLES if _expect(s) == set()]
    assert len(ok) >= 15
    assert len(SAMPLES) - len(ok) >= 45


@pytest.mark.parametrize("sample", SAMPLES, ids=[s.name for s in SAMPLES])
def test_corpus_sample(sample: Path, tmp_path: Path):
    dest = tmp_path / "sub"
    shutil.copytree(sample, dest, ignore=shutil.ignore_patterns("EXPECT"))
    found = check_submission(dest)
    assert {f.rule for f in found} == _expect(sample), found


def test_corpus_covers_every_rule():
    seen: set[str] = set()
    for s in SAMPLES:
        seen |= _expect(s)
    # file-level rules that need tmp files are covered further down in this file
    ast_rules = {"IMPORT_NOT_ALLOWED", "BANNED_CHESS_MODULE", "BANNED_BUILTIN", "DYNAMIC_ATTR",
                 "DUNDER_ACCESS", "FRAME_ACCESS", "DUNDER_STRING", "RESTRICTED_ATTR",
                 "SYNTAX_ERROR", "NOT_UTF8", "BAD_ENCODING_COOKIE", "SHADOWS_MODULE",
                 "NO_BOT_PY", "NON_PY_FILE", "BAD_FILENAME"}
    assert ast_rules <= seen


def test_rules_does_not_import_arena():
    text = Path(rules.__file__).read_text(encoding="utf-8")
    assert "import arena" not in text and "from arena" not in text


# ---------------------------------------------------------------- check_source

def test_finding_is_frozen_with_path_and_line():
    f = check_source(b"import x\nimport subprocess\n", "pkg/sub.py", set())
    assert f == [Finding("IMPORT_NOT_ALLOWED", "pkg/sub.py", 1, f[0].message, f[0].hint),
                 Finding("IMPORT_NOT_ALLOWED", "pkg/sub.py", 2, f[1].message, f[1].hint)]
    with pytest.raises(Exception):
        f[0].line = 3  # type: ignore[misc]
    assert all(x.message and x.hint for x in f)


def test_findings_sorted_by_path_line_rule():
    src = b"x = 1\neval('1')\nimport socket\nprint(__builtins__)\n"
    got = [(f.line, f.rule) for f in check_source(src, "a.py", set())]
    assert got == [(2, "BANNED_BUILTIN"), (3, "IMPORT_NOT_ALLOWED"), (4, "DUNDER_ACCESS")]


def test_import_os_hint_mentions_os_path():
    (f,) = check_source(b"import os\n", "bot.py", set())
    assert f.rule == "IMPORT_NOT_ALLOWED"
    assert "os.path" in f.hint


def test_os_path_is_fine_but_os_system_through_it_is_not():
    assert check_source(b"import os.path\nprint(os.path.join('a','b'))\n", "bot.py", set()) == []
    got = check_source(b"import os.path\nos.system('ls')\n", "bot.py", set())
    assert [(f.rule, f.line) for f in got] == [("IMPORT_NOT_ALLOWED", 2)]


def test_chess_submodules():
    assert check_source(b"import chess.pgn\nfrom chess import pgn\nfrom chess.pgn import read_game\n",
                        "bot.py", set()) == []
    got = check_source(b"from chess import engine\n", "bot.py", set())
    assert [f.rule for f in got] == ["BANNED_CHESS_MODULE"]
    got = check_source(b"import chess\nchess.engine.SimpleEngine\n", "bot.py", set())
    assert [f.rule for f in got] == ["BANNED_CHESS_MODULE"]


def test_extra_allowed_module_and_submodule():
    assert [f.rule for f in check_source(b"import numpy\n", "bot.py", set())] == ["IMPORT_NOT_ALLOWED"]
    assert check_source(b"import numpy\nimport numpy.linalg\nfrom numpy import array\n",
                        "bot.py", set(), extra_allowed=["numpy"]) == []
    assert [f.rule for f in check_source(b"import numpyx\n", "bot.py", set(), ["numpy"])] == [
        "IMPORT_NOT_ALLOWED"]


def test_local_and_relative_imports():
    src = b"from helpers import evaluate\nfrom engine.search import search\nfrom . import y\nfrom .z import q\n"
    assert check_source(src, "bot.py", {"helpers", "engine", "engine.search"}) == []
    assert [f.rule for f in check_source(b"import helpers\n", "bot.py", set())] == ["IMPORT_NOT_ALLOWED"]


def test_import_inside_function_and_try():
    src = b"def f():\n    try:\n        import ctypes\n    except ImportError:\n        pass\n"
    got = check_source(src, "bot.py", set())
    assert [(f.rule, f.line) for f in got] == [("IMPORT_NOT_ALLOWED", 3)]


def test_dynamic_attr_literal_is_allowed_but_aliasing_is_not():
    assert check_source(b"x = getattr(o, 'name')\nhasattr(o, 'y')\n", "bot.py", set()) == []
    assert [f.rule for f in check_source(b"g = getattr\n", "bot.py", set())] == ["DYNAMIC_ATTR"]
    assert [f.rule for f in check_source(b"getattr(o, n)\n", "bot.py", set())] == ["DYNAMIC_ATTR"]
    assert {f.rule for f in check_source(b"getattr(o, '__class__')\n", "bot.py", set())} == {
        "DYNAMIC_ATTR", "DUNDER_STRING"}


def test_dunder_allowlist_and_definitions():
    src = (b"class A:\n    def __init__(self):\n        self.x = 1\n"
           b"    def __lt__(self, o):\n        return self.x < o.x\n"
           b"if __name__ == '__main__':\n    print(A.__name__, A().__class__, A.__doc__)\n")
    assert check_source(src, "bot.py", set()) == []


def test_frame_walking_flagged_per_attribute():
    got = check_source(b"g.gi_frame.f_back.f_globals\n", "bot.py", set())
    assert [f.rule for f in got] == ["FRAME_ACCESS"] * 3


def test_dunder_string():
    assert [f.rule for f in check_source(b"x = '__globals__'\n", "bot.py", set())] == ["DUNDER_STRING"]
    assert check_source(b"x = '__main__'\n", "bot.py", set()) == []


def test_attrgetter_literal_ok_nonliteral_bad():
    ok = b"import operator\nf = operator.attrgetter('x', 'y.z')\n"
    assert check_source(ok, "bot.py", set()) == []
    bad = b"import operator\nf = operator.attrgetter(n)\n"
    assert [f.rule for f in check_source(bad, "bot.py", set())] == ["RESTRICTED_ATTR"]
    alias = b"from operator import attrgetter as ag\nf = ag('__globals__')\n"
    assert {f.rule for f in check_source(alias, "bot.py", set())} >= {"RESTRICTED_ATTR"}


def test_module_reexport_of_banned_module_is_flagged():
    got = check_source(b"import dataclasses\ndataclasses.inspect.currentframe()\n", "bot.py", set())
    assert [f.rule for f in got] == ["IMPORT_NOT_ALLOWED"]
    got = check_source(b"import random\nrandom._os.system('x')\n", "bot.py", set())
    assert [f.rule for f in got] == ["RESTRICTED_ATTR"]


def test_sys_restrictions():
    assert check_source(b"import sys\nsys.setrecursionlimit(5000)\nprint(sys.maxsize)\n", "bot.py", set()) == []
    assert [f.rule for f in check_source(b"from sys import modules\n", "bot.py", set())] == ["RESTRICTED_ATTR"]
    assert [f.rule for f in check_source(b"from sys import *\n", "bot.py", set())] == ["RESTRICTED_ATTR"]


def test_syntax_error_line():
    (f,) = check_source(b"x = 1\ny = (\n", "bot.py", set())
    assert f.rule == "SYNTAX_ERROR" and f.line >= 2


def test_not_utf8_and_bom_and_cookie():
    assert [f.rule for f in check_source(b"x = '\xff'\n", "bot.py", set())] == ["NOT_UTF8"]
    assert check_source(b"\xef\xbb\xbfx = 1\n", "bot.py", set()) == []
    assert check_source(b"# -*- coding: UTF_8 -*-\nx = 1\n", "bot.py", set()) == []
    assert check_source(b"# coding=utf8\nx = 1\n", "bot.py", set()) == []
    got = check_source(b"x = 1\n# -*- coding: utf-7 -*-\n", "bot.py", set())
    assert [(f.rule, f.line) for f in got] == [("BAD_ENCODING_COOKIE", 2)]
    got = check_source(b"# vim: set fileencoding=latin-1 :\n", "bot.py", set())
    assert [f.rule for f in got] == ["BAD_ENCODING_COOKIE"]


def test_deep_nesting_does_not_crash():
    src = b"x = " + b"(" * 150 + b"1" + b")" * 150 + b"\n" + b"y = " + b"-" * 5000 + b"1\n"
    got = check_source(src, "bot.py", set())
    assert got and all(f.rule == "SYNTAX_ERROR" for f in got)


def test_match_class_dunder_keyword():
    src = b"match x:\n    case C(__globals__=g):\n        pass\n"
    assert [f.rule for f in check_source(src, "bot.py", set())] == ["DUNDER_ACCESS"]


# ------------------------------------------------------------ check_submission

def _write(root: Path, rel: str, text: str | bytes = "x = 1\n") -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(text.encode() if isinstance(text, str) else text)


def _rules(root: Path, **kw) -> set[str]:
    return {f.rule for f in check_submission(root, **kw)}


def test_no_bot_py(tmp_path):
    _write(tmp_path, "helpers.py")
    assert _rules(tmp_path) == {"NO_BOT_PY"}


def test_non_py_file_and_pycache(tmp_path):
    _write(tmp_path, "bot.py")
    _write(tmp_path, "notes.txt", "hi")
    assert _rules(tmp_path) == {"NON_PY_FILE", "BAD_FILENAME"}
    _write(tmp_path, "__pycache__/x.pyc", b"\x00\x01")
    got = check_submission(tmp_path)
    paths = {f.path for f in got if f.rule == "NON_PY_FILE"}
    assert paths == {"notes.txt", "__pycache__", "__pycache__/x.pyc"}


def test_symlink_file_and_dir(tmp_path):
    _write(tmp_path, "bot.py")
    _write(tmp_path, "real/a.py")
    try:
        os.symlink(tmp_path / "real" / "a.py", tmp_path / "link.py")
        os.symlink(tmp_path / "real", tmp_path / "linkdir", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not supported here")
    got = check_submission(tmp_path)
    assert {(f.rule, f.path) for f in got} == {("SYMLINK", "link.py"), ("SYMLINK", "linkdir")}


def test_too_large(tmp_path):
    _write(tmp_path, "bot.py", "x = 1\n" + "# " + "a" * 100 + "\n")
    assert _rules(tmp_path, max_total_bytes=50) == {"TOO_LARGE"}
    assert _rules(tmp_path, max_total_bytes=10_000) == set()
    (f,) = check_submission(tmp_path, max_total_bytes=50)
    assert f.line == 0


def test_too_many_files(tmp_path):
    _write(tmp_path, "bot.py")
    for i in range(50):
        _write(tmp_path, f"m{i}.py")
    assert _rules(tmp_path) == {"TOO_MANY_FILES"}
    assert _rules(tmp_path, max_files=51) == set()


def test_bad_filename(tmp_path):
    _write(tmp_path, "bot.py")
    _write(tmp_path, "my-helper.py")
    _write(tmp_path, "9lives.py")
    got = check_submission(tmp_path)
    assert {(f.rule, f.path) for f in got} == {("BAD_FILENAME", "my-helper.py"), ("BAD_FILENAME", "9lives.py")}


@pytest.mark.parametrize("rel", ["json.py", "random.py", "chess.py", "harness.py", "runner.py",
                                 "supervisor.py", "os.py", "json/__init__.py", "chess/x.py"])
def test_shadows_module(tmp_path, rel):
    _write(tmp_path, "bot.py")
    _write(tmp_path, rel)
    got = check_submission(tmp_path)
    assert [f.rule for f in got] == ["SHADOWS_MODULE"]


def test_nested_stdlib_name_is_not_shadowing(tmp_path):
    _write(tmp_path, "bot.py", "from pkg import json\n")
    _write(tmp_path, "pkg/json.py")
    assert check_submission(tmp_path) == []


def test_local_modules_and_findings_use_relative_slash_paths(tmp_path):
    _write(tmp_path, "bot.py", "from engine.search import search\n")
    _write(tmp_path, "engine/search.py", "import socket\n")
    got = check_submission(tmp_path)
    assert [(f.rule, f.path, f.line) for f in got] == [("IMPORT_NOT_ALLOWED", "engine/search.py", 1)]


def test_syntax_error_reported_with_path(tmp_path):
    _write(tmp_path, "bot.py", "def f(:\n")
    got = check_submission(tmp_path)
    assert [(f.rule, f.path, f.line) for f in got] == [("SYNTAX_ERROR", "bot.py", 1)]


def test_clean_submission_is_empty(tmp_path):
    _write(tmp_path, "bot.py", "import random\n\ndef choose(board):\n    return random.choice(list(board.legal_moves))\n")
    assert check_submission(tmp_path) == []


def test_extra_allowed_threaded_through_submission(tmp_path):
    _write(tmp_path, "bot.py", "import numpy\n")
    assert _rules(tmp_path) == {"IMPORT_NOT_ALLOWED"}
    assert _rules(tmp_path, extra_allowed=["numpy"]) == set()


def test_chess_banned_module_reached_through_pgn_namespace():
    src = b"import chess.pgn\nchess.pgn.chess.engine.SimpleEngine\n"
    assert [f.rule for f in check_source(src, "bot.py", set())] == ["BANNED_CHESS_MODULE"]
    src = b"from chess import pgn\npgn.chess.polyglot\n"
    assert [f.rule for f in check_source(src, "bot.py", set())] == ["BANNED_CHESS_MODULE"]


def test_module_reexport_via_local_helper_stdlib_name():
    src = b"from helpers import random\nrandom._os.system('x')\n"
    assert [f.rule for f in check_source(src, "bot.py", {"helpers"})] == ["RESTRICTED_ATTR"]


# ------------------------------------------------------------ fix round 1

import subprocess
import sys
import time


def test_reexport_table_has_known_entries():
    from harness._reexports import REEXPORTS
    assert REEXPORTS["random"]["_os"] == "os"
    assert REEXPORTS["enum"]["bltns"] == "builtins"
    assert REEXPORTS["dataclasses"]["_thread"] == "_thread"
    assert REEXPORTS["dataclasses"]["inspect"] == "inspect"
    assert REEXPORTS["typing"]["sys"] == "sys"
    assert REEXPORTS["typing"]["contextlib"] == "contextlib"
    assert REEXPORTS["string"]["_re"] == "re"
    assert REEXPORTS["os.path"]["stat"] == "stat"
    assert REEXPORTS["chess.pgn"]["chess"] == "chess"
    assert REEXPORTS["chess"]["pgn"] == "chess.pgn"
    assert REEXPORTS["os"]["path"] == "os.path"


@pytest.mark.skipif(sys.version_info[:2] != (3, 12), reason="table is generated under the sandbox Python 3.12")
def test_reexport_table_matches_regeneration():
    chess = pytest.importorskip("chess")
    if chess.__version__ != "1.11.2":
        pytest.skip("table is generated with chess 1.11.2")
    from tests.tools import gen_reexports
    path = Path(rules.__file__).with_name("_reexports.py")
    assert gen_reexports.render(gen_reexports.build()) == path.read_text(encoding="utf-8")


def test_checker_never_imports_or_runs_planted_pyc(tmp_path):
    team = tmp_path / "team"
    team.mkdir()
    marker = tmp_path / "MARKER"
    src = tmp_path / "src_stats.py"
    src.write_text(f"open({str(marker)!r}, 'w').write('ran')\n")
    import py_compile
    py_compile.compile(str(src), cfile=str(team / "statistics.pyc"))
    (team / "bot.py").write_text("import statistics\nimport random\nfrom enum import Enum\nimport chess.pgn\n"
                                 "x = statistics.mean([1])\n")
    code = ("import sys\nsys.path.insert(0, sys.argv[1])\nsys.path.append(sys.argv[2])\n"
            "from harness.rules import check_submission\n"
            "print(sorted({f.rule for f in check_submission(sys.argv[1])}))\n"
            "print('statistics' in sys.modules, 'chess' in sys.modules, 'random' in sys.modules)\n")
    repo_kit = str(Path(rules.__file__).resolve().parent.parent)
    r = subprocess.run([sys.executable, "-c", code, str(team), repo_kit], capture_output=True, text=True,
                       timeout=60)
    assert r.returncode == 0, r.stderr
    assert not marker.exists()
    assert r.stdout.split("\n")[0] == "['BAD_FILENAME', 'NON_PY_FILE']"
    assert r.stdout.split("\n")[1] == "False False False"


@pytest.mark.slow
def test_adversarial_megabyte_file_checks_quickly():
    # Guards against the quadratic resolve() blow-up (~50 s for 1 MB before memoisation).
    # Measures this process's CPU time, not wall time, so a busy laptop doesn't flake it.
    line = "x = chess" + ".pgn.chess" * 100 + "\n"
    src = ("import chess.pgn\n" + line * (1_000_000 // len(line))).encode()
    assert len(src) > 900_000
    t0 = time.process_time()
    got = check_source(src, "bot.py", set())
    assert time.process_time() - t0 < 15
    assert {f.rule for f in got} == {"MODULE_AS_VALUE"}


def test_frame_access_is_exact_names_only():
    ok = b"class T:\n    def __init__(self):\n        self.f_score = 1\n        self.tb_hits = 0\n        self.gi_x = 1\n"
    assert check_source(ok, "bot.py", set()) == []
    for name in ("f_back", "f_globals", "f_locals", "tb_frame", "tb_next", "gi_frame", "gi_yieldfrom",
                 "cr_await", "cr_origin", "ag_frame", "ag_await", "f_generator", "gi_suspended"):
        got = check_source(f"x.{name}\n".encode(), "bot.py", set())
        assert [f.rule for f in got] == ["FRAME_ACCESS"], name


def test_cookie_after_bom_is_checked():
    got = check_source(b"\xef\xbb\xbf# coding: utf-7\nx = 1\n", "bot.py", set())
    assert [(f.rule, f.line) for f in got] == [("BAD_ENCODING_COOKIE", 1)]


def test_module_exports_resolve_team_reexports():
    src = b"import helpers\nhelpers.r._os\n"
    assert check_source(src, "bot.py", {"helpers"}) == []  # no export info and nothing private to see
    got = check_source(src, "bot.py", {"helpers"}, module_exports={"helpers": {"r": "random"}})
    assert [f.rule for f in got] == ["RESTRICTED_ATTR"]
    got = check_source(b"import helpers\nh = helpers\n", "bot.py", {"helpers"})
    assert [f.rule for f in got] == ["MODULE_AS_VALUE"]


def test_getattr_literal_gets_member_check_on_modules():
    got = check_source(b"import sys\ngetattr(sys, 'modules')\n", "bot.py", set())
    assert [f.rule for f in got] == ["RESTRICTED_ATTR"]
    assert check_source(b"import sys\ngetattr(sys, 'maxsize')\n", "bot.py", set()) == []


def test_slots_allowed_only_outside_functions():
    assert check_source(b"class A:\n    __slots__ = ('x',)\n__all__ = []\n__version__ = '1'\n", "bot.py", set()) == []
    got = check_source(b"def f():\n    __all__ = 1\n", "bot.py", set())
    assert [f.rule for f in got] == ["DUNDER_ACCESS"]


def test_hints_for_stderr_and_zobrist():
    (f,) = check_source(b"import sys\nsys.stderr\n", "bot.py", set())
    assert "print" in f.hint and "log" in f.hint
    got = check_source(b"import chess.polyglot\n", "bot.py", set())
    assert "zobrist" in got[0].hint.lower()


# ------------------------------------------------------------ fix round 2

def test_ten_module_reexport_chain_is_followed_to_a_fixed_point(tmp_path):
    _write(tmp_path, "bot.py", "from m0 import r\nr.bltns\n")
    for i in range(11):
        _write(tmp_path, f"m{i}.py", f"from m{i + 1} import r\n")
    _write(tmp_path, "m11.py", "import enum as r\n")
    assert {f.rule for f in check_submission(tmp_path)} == {"IMPORT_NOT_ALLOWED"}


def test_extra_allowed_module_is_tracked_with_empty_members():
    kw = dict(extra_allowed=["numpy"])
    got = check_source(b"import numpy as np\nx = np\n", "bot.py", set(), **kw)
    assert [f.rule for f in got] == ["MODULE_AS_VALUE"]
    got = check_source(b"import numpy as np\nnp._core\n", "bot.py", set(), **kw)
    assert [f.rule for f in got] == ["RESTRICTED_ATTR"]
    assert check_source(b"import numpy as np\nnp.array([1])\n", "bot.py", set(), **kw) == []


def test_function_local_names_shadow_module_aliases():
    ok = (b"import time\nimport random\nimport copy\n\n"
          b"def f(board, time):\n    return time / 30\n"
          b"def g(random=0.5):\n    return random\n"
          b"def h(board):\n    copy = board.copy()\n    return copy\n")
    assert check_source(ok, "bot.py", set()) == []


def test_ambiguous_module_name_same_scope():
    got = check_source(b"import copy\nboard = 1\ncopy = board.copy()\n", "bot.py", set())
    assert [(f.rule, f.line) for f in got] == [("AMBIGUOUS_MODULE_NAME", 3)]
    got = check_source(b"import math as d\nimport enum as d\nd.bltns\n", "bot.py", set())
    assert {f.rule for f in got} == {"AMBIGUOUS_MODULE_NAME", "IMPORT_NOT_ALLOWED"}
    # the common idiom stays fine
    assert check_source(b"try:\n    import chess.pgn\nexcept ImportError:\n    chess = None\n", "bot.py", set()) == []


def test_different_scopes_do_not_collide_but_each_is_checked():
    src = b"def f():\n    import enum as e\n    return e.bltns\ndef g():\n    import math as e\n    return e.pi\n"
    got = check_source(src, "bot.py", set())
    assert [(f.rule, f.line) for f in got] == [("IMPORT_NOT_ALLOWED", 3)]


def test_getattr_literal_yielding_module_is_module_as_value():
    got = check_source(b"import statistics\nr = getattr(statistics, 'random')\n", "bot.py", set())
    assert [f.rule for f in got] == ["MODULE_AS_VALUE"]
    got = check_source(b"import statistics\ngetattr(statistics, 'random')._os\n", "bot.py", set())
    assert [f.rule for f in got] == ["RESTRICTED_ATTR"]


def test_import_in_class_body():
    got = check_source(b"class K:\n    import random\n", "bot.py", set())
    assert [(f.rule, f.line) for f in got] == [("IMPORT_IN_CLASS", 2)]
    assert "top of the file" in got[0].hint


def test_singledispatch_hint_and_names():
    got = check_source(b"import functools\nfunctools.singledispatchmethod\n", "bot.py", set())
    assert [f.rule for f in got] == ["RESTRICTED_ATTR"]
    assert "isinstance" in got[0].hint


def test_literal_and_annotated_annotation_shapes():
    ok = b"from typing import Literal, Annotated\nx: Literal['not an expr', 2]\ny: Annotated[int, 'free text']\nz: dict[str, 3]\n"
    assert check_source(ok, "bot.py", set()) == []
    assert [f.rule for f in check_source(b"x: 3\n", "bot.py", set())] == ["BAD_ANNOTATION"]
    assert [f.rule for f in check_source(b"x: dict['not an expr', int]\n", "bot.py", set())] == ["BAD_ANNOTATION"]


# ------------------------------------------------------------ fix round 3

def test_class_body_reads_module_binding_before_assignment():
    src = b"import enum as e\nclass K:\n    v = e.bltns\n    e = 0\n"
    assert [f.rule for f in check_source(src, "bot.py", set())] == ["IMPORT_NOT_ALLOWED"]
    src = b"import enum as e\nclass K:\n    e = 0\n    def m(self):\n        return e\n"
    assert [f.rule for f in check_source(src, "bot.py", set())] == ["MODULE_AS_VALUE"]


def test_team_star_export_includes_underscore_and_all_names():
    exports = {"helpers": {"_e": "enum", "pub": "random"}}
    src = b"from helpers import *\n_e.bltns\n"
    got = check_source(src, "bot.py", {"helpers"}, module_exports=exports)
    assert [f.rule for f in got] == ["IMPORT_NOT_ALLOWED"]


def test_star_import_from_functools_is_restricted():
    got = check_source(b"from functools import *\n", "bot.py", set())
    assert [f.rule for f in got] == ["RESTRICTED_ATTR"]


def test_none_assignment_only_ignored_next_to_an_import_in_same_scope():
    assert check_source(b"import enum as e\ndef f():\n    e = None\n    return e\n", "bot.py", set()) == []
    ok = b"try:\n    import chess.pgn\nexcept ImportError:\n    chess = None\n"
    assert check_source(ok, "bot.py", set()) == []
    got = check_source(b"import enum as e\ne = None\n", "bot.py", set())
    assert got == []


def test_module_attr_write_reports_line_and_hint():
    got = check_source(b"import os.path\nx = 1\nos.path.normpath = len\n", "bot.py", set())
    assert [(f.rule, f.line) for f in got] == [("MODULE_ATTR_WRITE", 3)]
    assert "own variables or classes" in got[0].hint


def test_module_attr_write_allowed_on_team_modules_and_own_objects():
    src = b"import helpers\nhelpers.CACHE = {}\ndel helpers.CACHE\nclass E:\n    pass\nE.depth = 3\n"
    assert check_source(src, "bot.py", {"helpers"}) == []
