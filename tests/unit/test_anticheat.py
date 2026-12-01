"""Anti-cheat evidence (T17): engine match rate and code similarity."""
from __future__ import annotations

import json
import random
import re
from pathlib import Path

import chess
import chess.pgn

from arena.anticheat import (EngineStats, engine_report, fingerprints, game_moves_from_json,
                             game_moves_from_pgn, similarity, similarity_report)

ROOT = Path(__file__).resolve().parents[2]
KIT = ROOT / "starter_kit" / "bots"


def fake_engine(board, move):
    """'Best' move = the alphabetically first legal UCI move; any other costs 50 cp."""
    top = sorted(m.uci() for m in board.legal_moves)[:3]
    return top, 0.0 if move.uci() == top[0] else 50.0


def planted_pgn(path: Path, plies: int = 140) -> None:
    rng = random.Random(3)
    board = chess.Board()
    game = chess.pgn.Game()
    game.headers.update(White="engine-user", Black="honest")
    node = game
    while len(board.move_stack) < plies and not board.is_game_over():
        legal = sorted(board.legal_moves, key=lambda m: m.uci())
        move = legal[0] if board.turn == chess.WHITE else rng.choice(legal[1:] or legal)
        node = node.add_variation(move)
        board.push(move)
    path.write_text(str(game), encoding="utf-8")


def test_planted_engine_moves_are_flagged(tmp_path):
    pgn = tmp_path / "planted.pgn"
    planted_pgn(pgn)
    stats = engine_report(game_moves_from_pgn(pgn, skip_plies=6), fake_engine)
    assert stats["engine-user"].flagged and stats["engine-user"].top1_rate == 1.0
    assert stats["engine-user"].moves >= 40
    assert not stats["honest"].flagged and stats["honest"].acpl > 20


def test_too_few_moves_never_flags():
    s = EngineStats("x", moves=39, top1=39, top3=39, cpl=[0.0] * 39)
    assert not s.flagged
    s.moves, s.top1, s.top3, s.cpl = 40, 40, 40, [0.0] * 40
    assert s.flagged


def test_moves_from_game_json_skip_book(tmp_path):
    g = {"white": "a", "black": "b", "moves": ["e2e4", "e7e5", "g1f3", "b8c6"],
         "records": [{"ply": 3, "color": "white", "uci": "g1f3"},
                     {"ply": 4, "color": "black", "uci": "b8c6"}]}
    f = tmp_path / "S1-B1-G1.json"
    f.write_text(json.dumps(g), encoding="utf-8")
    got = [(t, b.fen().split()[0], m.uci()) for t, b, m in game_moves_from_json(f)]
    assert [(t, m) for t, _, m in got] == [("a", "g1f3"), ("b", "b8c6")]
    assert got[0][1] == "rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR"


def renamed_copy(src: str) -> str:
    """A 'disguised' copy: identifiers renamed, comments and docstrings changed."""
    out = re.sub(r"#.*", "# my own idea", src)
    for old, new in [("evaluate", "score_position"), ("board", "b"), ("depth", "d"),
                     ("alpha", "lo"), ("beta", "hi"), ("best", "top"), ("move", "mv"),
                     ("VALUES", "WORTH"), ("score", "val")]:
        out = re.sub(rf"\b{old}\b", new, out)
    return out


def test_renamed_reference_engine_is_flagged(tmp_path):
    ref = (KIT / "minimax_bot" / "bot.py").read_text(encoding="utf-8")
    team = tmp_path / "sneaky"
    team.mkdir()
    (team / "bot.py").write_text(renamed_copy(ref), encoding="utf-8")
    rows = similarity_report({"sneaky": team}, {"famous-engine": KIT / "minimax_bot"})
    assert rows and rows[0]["b"] == "famous-engine" and rows[0]["score"] >= 0.8


def test_independent_baselines_not_flagged():
    teams = {n: KIT / n for n in ("random_bot", "greedy_bot", "minimax_bot")}
    assert similarity_report(teams) == []
    fa = fingerprints((KIT / "minimax_bot" / "bot.py").read_text(encoding="utf-8"))
    assert similarity(fa, fa) == 1.0
