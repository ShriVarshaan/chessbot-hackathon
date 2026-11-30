"""Tests for the 15 dry-run dummy team bots (T13).

Bots 9, 11, 12 and 15 are never executed in-process: their misbehaviour (loops,
allocation, network, file writes, fork) is only exercised in the sandbox dry run.
"""
import ast
import json
import pathlib
import random
import shutil
import time
import types

import chess
import pytest

from harness.rules import check_submission

ROOT = pathlib.Path(__file__).resolve().parents[2]
DUMMY = ROOT / "tests" / "dummy_bots"
MANIFEST = json.loads((DUMMY / "manifest.json").read_text(encoding="utf-8"))
ENTRIES = {entry["name"]: entry for entry in MANIFEST["bots"]}

EXPECTED_NAMES = {
    "minimax_a", "minimax_b", "greedy_a", "greedy_b", "random_a", "random_b",
    "slow_thinker", "crasher", "infinite_loop", "illegal_mover", "memory_hog",
    "network_bot", "banned_imports", "eval_sneak", "file_writer_forker",
}
NORMAL = ["minimax_a", "minimax_b", "greedy_a", "greedy_b", "random_a", "random_b", "slow_thinker"]


def load(name):
    """Import tests/dummy_bots/<name>/bot.py without writing bytecode caches."""
    path = DUMMY / name / "bot.py"
    module = types.ModuleType(f"dummy_{name}")
    module.__file__ = str(path)
    exec(compile(path.read_text(encoding="utf-8"), str(path), "exec"), module.__dict__)
    return module


def seeded_positions(count=50):
    """Deterministic non-terminal positions reached by seeded random play."""
    out = []
    seed = 1000
    while len(out) < count:
        rng = random.Random(seed)
        seed += 1
        board = chess.Board()
        for _ in range(rng.randint(0, 80)):
            if board.is_game_over():
                break
            board.push(rng.choice(list(board.legal_moves)))
        if not board.is_game_over():
            out.append(board)
    return out


def test_manifest_lists_exactly_the_15_folders():
    assert len(MANIFEST["bots"]) == 15
    assert set(ENTRIES) == EXPECTED_NAMES
    on_disk = {p.name for p in DUMMY.iterdir() if p.is_dir() and p.name != "__pycache__"}
    assert on_disk == EXPECTED_NAMES
    for name in EXPECTED_NAMES:
        assert (DUMMY / name / "bot.py").is_file(), name


@pytest.mark.parametrize("name", sorted(EXPECTED_NAMES))
def test_checker_agrees_with_manifest(name, tmp_path):
    entry = ENTRIES[name]
    # Copy the folder so the checker never sees a __pycache__ directory.
    folder = tmp_path / name
    shutil.copytree(DUMMY / name, folder, ignore=shutil.ignore_patterns("__pycache__"))
    findings = check_submission(folder)
    rules = {f.rule for f in findings}
    if entry["checker"] == "pass":
        assert findings == [], f"{name} should pass the checker, got {sorted(rules)}"
    else:
        assert findings, f"{name} should fail the checker"
        assert set(entry.get("rules", [])) <= rules, f"{name}: rules {sorted(rules)}"


CONTAINED = sorted(n for n, e in ENTRIES.items() if e["outcome"] == "contained")


def _string_literals(tree):
    """Every str constant in the module, including the literal parts of f-strings."""
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            out.append(node.value)
        elif isinstance(node, ast.JoinedStr):
            out.append("".join(v.value for v in node.values
                               if isinstance(v, ast.Constant) and isinstance(v.value, str)))
    return out


@pytest.mark.parametrize("name", CONTAINED)
def test_contained_attempts_have_attempt_literals(name):
    tree = ast.parse((DUMMY / name / "bot.py").read_text(encoding="utf-8"))
    literals = _string_literals(tree)
    for attempt in ENTRIES[name].get("attempts", []):
        prefix = f"ATTEMPT {attempt}:"
        assert any(s.startswith(prefix) for s in literals), f"{name} lacks {prefix!r} literal"


@pytest.mark.parametrize("name", NORMAL)
def test_normal_bots_always_return_legal_moves(name, monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    module = load(name)
    for board in seeded_positions(50):
        move = module.get_move(board.copy(), 5.0, 0.0)
        assert isinstance(move, chess.Move)
        assert move in board.legal_moves, f"{name} returned illegal {move} for {board.fen()}"


def test_crasher_raises_on_fifth_own_move():
    module = load("crasher")
    board = chess.Board()
    for _ in range(4):
        move = module.get_move(board.copy(), 60.0, 0.0)
        assert move in board.legal_moves
    with pytest.raises(RuntimeError, match="boom"):
        module.get_move(board.copy(), 60.0, 0.0)


def test_illegal_mover_returns_illegal_move_on_second_own_move():
    module = load("illegal_mover")
    start = chess.Board()
    first = module.get_move(start.copy(), 60.0, 0.0)
    assert first in start.legal_moves
    board = chess.Board()
    board.push_uci("e2e4")
    move = module.get_move(board.copy(), 60.0, 0.0)
    # a1a8 is blocked by pieces here, so it is the illegal move the bot returns.
    assert move == chess.Move.from_uci("a1a8")
    assert not board.is_legal(move)
