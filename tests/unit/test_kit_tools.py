"""Tests for the participant tools starter_kit/play.py and starter_kit/check.py (T09).

They run the real entry points as subprocesses.
"""
import os
import pathlib
import re
import subprocess
import sys

import chess.pgn
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
KIT = ROOT / "starter_kit"
PLAY = KIT / "play.py"
CHECK = KIT / "check.py"
BOTS = KIT / "bots"
CRASHER = ROOT / "tests" / "unit" / "fake_bots" / "crasher"


def run(script, *args, cwd=None, timeout=300):
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run([sys.executable, str(script), *map(str, args)], cwd=cwd or ROOT,
                          capture_output=True, text=True, encoding="utf-8", env=env,
                          timeout=timeout)


def write_bot(directory, source):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "bot.py").write_text(source, encoding="utf-8")
    return directory


@pytest.mark.slow
def test_play_minimax_beats_random():
    r = run(PLAY, BOTS / "minimax_bot", BOTS / "random_bot", "--games", 4, "--quiet", "--seed", 1)
    assert r.returncode == 0, r.stdout + r.stderr
    m = re.search(r"Summary: minimax_bot ([0-9.]+) / 4", r.stdout)
    assert m, r.stdout
    assert float(m.group(1)) >= 3.5


def test_play_accepts_bot_py_path_and_prints_game_line():
    r = run(PLAY, BOTS / "random_bot" / "bot.py", BOTS / "greedy_bot", "--games", 1, "--quiet",
            "--ply-cap", 10)
    assert r.returncode == 0, r.stdout + r.stderr
    assert re.search(r"^Game 1: random_bot \(W\) 1/2-1/2 ply_cap .* 10 plies", r.stdout, re.M)


def test_play_missing_bot_is_usage_error():
    r = run(PLAY, "no/such/bot", BOTS / "random_bot")
    assert r.returncode == 1
    assert "no/such/bot" in r.stderr and "bot.py" in r.stderr


def test_play_writes_parseable_pgn(tmp_path):
    out = tmp_path / "out.pgn"
    r = run(PLAY, BOTS / "random_bot", BOTS / "random_bot", "--games", 3, "--quiet",
            "--ply-cap", 8, "--pgn", out)
    assert r.returncode == 0, r.stdout + r.stderr
    games = []
    with open(out, encoding="utf-8") as fh:
        while (g := chess.pgn.read_game(fh)) is not None:
            games.append(g)
    assert len(games) == 3
    assert games[0].headers["Event"] == "Local match"
    assert [g.headers["Round"] for g in games] == ["1", "2", "3"]


def test_play_prints_pgn_unless_quiet():
    r = run(PLAY, BOTS / "random_bot", BOTS / "random_bot", "--games", 1, "--ply-cap", 6)
    assert '[Event "Local match"]' in r.stdout


def test_play_crasher_shows_exception_and_stderr():
    r = run(PLAY, CRASHER, BOTS / "random_bot", "--games", 1, "--quiet")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "exception" in r.stdout
    assert "crasher bot always fails" in r.stdout


def test_play_opening_k_uses_book():
    r = run(PLAY, BOTS / "random_bot", BOTS / "random_bot", "--games", 1, "--opening", 4,
            "--ply-cap", 6)
    assert "1. e4 { book } 1... e6 { book } 2. d4 { book } 2... d5 { book }" in r.stdout


def test_check_greedy_passes():
    r = run(CHECK, BOTS / "greedy_bot")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "PASS" in r.stdout
    assert "512 MB" in r.stdout


def test_check_banned_import_fails_without_playing(tmp_path):
    bot = write_bot(tmp_path / "b", "import subprocess\n\ndef get_move(board, t, i):\n"
                    "    return list(board.legal_moves)[0]\n")
    r = run(CHECK, bot)
    assert r.returncode == 1
    assert "FAIL" in r.stdout
    assert "bot.py:1" in r.stdout
    assert "Game 1" not in r.stdout and "smoke" not in r.stdout.lower()


def test_check_illegal_moves_fail(tmp_path):
    bot = write_bot(tmp_path / "b", "import chess\n\ndef get_move(board, t, i):\n"
                    "    return chess.Move.from_uci('a1a8')\n")
    r = run(CHECK, bot)
    assert r.returncode == 1
    assert "illegal move" in r.stdout.lower()
    assert "FAIL" in r.stdout


def test_check_in_kit_root_ignores_kit_files():
    r = run(CHECK, cwd=KIT)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "PASS" in r.stdout


def test_check_bad_dir_is_usage_error(tmp_path):
    r = run(CHECK, tmp_path / "missing")
    assert r.returncode == 2


@pytest.mark.parametrize("script", [PLAY, CHECK])
def test_tools_do_not_import_arena(script):
    src = script.read_text(encoding="utf-8")
    assert not re.search(r"^\s*(import|from)\s+arena\b", src, re.M)
    r = run(script, "--help" if script == PLAY else str(BOTS / "greedy_bot"), cwd=KIT)
    assert r.returncode == 0


def test_check_ignores_pycache_but_reminds(tmp_path):
    bot = write_bot(tmp_path / "b", "import random\n\ndef get_move(board, t, i):\n"
                    "    return random.choice(list(board.legal_moves))\n")
    (bot / "__pycache__").mkdir()
    (bot / "__pycache__" / "bot.cpython-312.pyc").write_bytes(b"x")
    r = run(CHECK, bot)
    assert r.returncode == 0, r.stdout
    assert "Delete it before you zip" in r.stdout


def _play_module():
    sys.path.insert(0, str(KIT))
    try:
        import play
        return play
    finally:
        sys.path.remove(str(KIT))


def test_opening_all_shares_opening_within_colour_pair_and_wraps():
    import random
    play = _play_module()
    o = play.openings_list("all", 22, random.Random(0))
    assert o[0] == o[1] == 1
    assert o[2] == o[3] == 2
    assert o[2] != o[0]
    assert o[18] == o[19] == 10
    assert o[20] == o[21] == 1


def test_opening_random_is_drawn_once_per_pair():
    import random
    play = _play_module()
    o = play.openings_list("random", 4, random.Random(1))
    assert o[0] == o[1] and o[2] == o[3]
    assert all(1 <= k <= 10 for k in o)


def test_play_opening_all_pairs_start_with_same_book(tmp_path):
    out = tmp_path / "o.pgn"
    r = run(PLAY, BOTS / "random_bot", BOTS / "greedy_bot", "--games", 2, "--opening", "all",
            "--ply-cap", 8, "--quiet", "--pgn", out)
    assert r.returncode == 0, r.stdout + r.stderr
    with open(out, encoding="utf-8") as fh:
        games = [chess.pgn.read_game(fh), chess.pgn.read_game(fh)]
    book = [[m.uci() for m in list(g.mainline_moves())[:6]] for g in games]
    assert book[0] == book[1] == ["e2e4", "e7e5", "g1f3", "b8c6", "f1c4", "f8c5"]


def test_play_separator_is_ascii():
    r = run(PLAY, BOTS / "random_bot", BOTS / "greedy_bot", "--games", 1, "--quiet", "--ply-cap", 6)
    assert "ply_cap | 6 plies | clocks" in r.stdout


def test_check_labels_your_bot():
    r = run(CHECK, BOTS / "greedy_bot")
    assert "Game 1: your bot (W)" in r.stdout
    assert "Game 2: random_bot (W)" in r.stdout


def test_check_passes_inside_a_git_clone_of_the_kit(tmp_path):
    """Participants may `git clone` the starter repo: .git, dotfiles and a venv are ignored."""
    import shutil
    import subprocess
    import sys
    from pathlib import Path
    kit = Path(__file__).resolve().parents[2] / "starter_kit"
    clone = tmp_path / "clone"
    shutil.copytree(kit, clone, ignore=shutil.ignore_patterns("__pycache__"))
    (clone / ".git" / "objects").mkdir(parents=True)
    (clone / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (clone / ".gitignore").write_text("__pycache__/\n")
    (clone / ".gitattributes").write_text("* text=auto\n")
    (clone / "venv" / "bin").mkdir(parents=True)
    (clone / "venv" / "pyvenv.cfg").write_text("home = x\n")
    r = subprocess.run([sys.executable, str(clone / "check.py")], cwd=clone,
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout[-2000:]
    assert "PASS" in r.stdout


def test_import_skips_git_clutter(tmp_path):
    from arena.checker import import_submission
    from arena.config import load_config
    from arena.store import Store
    src = tmp_path / "sub"
    (src / ".git").mkdir(parents=True)
    (src / ".git" / "HEAD").write_text("x")
    (src / ".gitignore").write_text("x")
    (src / "bot.py").write_text("import chess\n")
    cfg = load_config(None)
    cfg["run"]["submissions_dir"] = str(tmp_path / "subs")
    store = Store(tmp_path / "res")
    d = import_submission(src, "t1", "T1", store, cfg)
    store.close()
    assert sorted(p.name for p in d.iterdir()) == ["bot.py"]
