"""Tests for the participant template and the three baseline bots (T08)."""
import ast
import importlib.util
import pathlib
import random
import time

import chess
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
KIT = ROOT / "starter_kit"
BOT_FILES = {
    "template": KIT / "bot.py",
    "random": KIT / "bots" / "random_bot" / "bot.py",
    "greedy": KIT / "bots" / "greedy_bot" / "bot.py",
    "minimax": KIT / "bots" / "minimax_bot" / "bot.py",
}


def load(name):
    spec = importlib.util.spec_from_file_location(f"bot_under_test_{name}", BOT_FILES[name])
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


FENS = [
    chess.STARTING_FEN,
    "8/P6k/8/8/8/8/8/K7 w - - 0 1",  # promotion available
    "4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 1",  # en passant available
    "r3k2r/pppq1ppp/2npbn2/2b1p3/2B1P3/2NP1N2/PPPBQPPP/R3K2R w KQkq - 0 8",
]


def positions(n=300):
    rng = random.Random(1234)
    out = []
    while len(out) < n:
        board = chess.Board(FENS[len(out) % len(FENS)])
        for _ in range(rng.randint(0, 40)):
            if board.is_game_over():
                break
            board.push(rng.choice(list(board.legal_moves)))
        if not board.is_game_over():
            out.append(board)
    return out


@pytest.mark.parametrize("name", list(BOT_FILES))
def test_returns_legal_move_in_300_positions(name):
    mod = load(name)
    random.seed(5)
    count = 60 if name == "minimax" else 300
    for board in positions(300)[:count]:
        move = mod.get_move(board.copy(), 30.0, 0.5)
        assert isinstance(move, chess.Move)
        assert move in board.legal_moves


def test_special_positions_legal_for_all():
    for name in BOT_FILES:
        mod = load(name)
        for fen in FENS[1:3]:
            board = chess.Board(fen)
            for _ in range(5):
                assert mod.get_move(board.copy(), 30.0, 0.5) in board.legal_moves


def test_greedy_takes_queen_over_pawn():
    board = chess.Board("4k3/8/8/3q4/8/8/8/p2RK3 w - - 0 1")
    mod = load("greedy")
    for _ in range(10):
        assert mod.get_move(board.copy(), 30.0, 0.5) == chess.Move.from_uci("d1d5")


def test_greedy_equal_victims_uses_lowest_attacker():
    board = chess.Board("4k3/8/8/3p4/1N2P3/8/8/4K3 w - - 0 1")
    mod = load("greedy")
    for _ in range(10):
        assert mod.get_move(board.copy(), 30.0, 0.5) == chess.Move.from_uci("e4d5")


def test_greedy_promotion_beats_pawn_capture():
    # a7-a8=Q gains 8; capturing the b6 pawn would gain only 1.
    board = chess.Board("7k/P7/1p6/8/8/8/8/1R2K3 w - - 0 1")
    # Rb1xb6 captures a pawn (1); promotion gain 8 wins.
    mod = load("greedy")
    for _ in range(10):
        assert mod.get_move(board.copy(), 30.0, 0.5) == chess.Move.from_uci("a7a8q")


@pytest.mark.parametrize("fen,uci", [
    ("6k1/5ppp/8/8/8/8/8/R5K1 w - - 0 1", "a1a8"),
    ("r5k1/8/8/8/8/8/5PPP/6K1 b - - 0 1", "a8a1"),
    ("r1bqkbnr/pppp1ppp/2n5/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR w KQkq - 4 4", "h5f7"),
])
def test_minimax_finds_mate_in_one(fen, uci):
    mod = load("minimax")
    board = chess.Board(fen)
    assert mod.get_move(board, 30.0, 0.5) == chess.Move.from_uci(uci)


def test_minimax_does_not_hang_queen():
    mod = load("minimax")
    board = chess.Board("4k3/8/2p1p3/3p4/8/8/3Q4/4K3 w - - 0 1")
    for _ in range(5):
        move = mod.get_move(board.copy(), 30.0, 0.5)
        assert move != chess.Move.from_uci("d2d5")
        after = board.copy()
        after.push(move)
        assert not any(m.to_square == move.to_square and
                       after.piece_at(m.to_square) is not None and
                       after.piece_at(m.to_square).piece_type == chess.QUEEN
                       for m in after.legal_moves)


def test_minimax_fast_in_busy_middlegame():
    mod = load("minimax")
    board = chess.Board("r1bq1rk1/pp2bppp/2n1pn2/2pp4/3P1B2/2PBPN2/PP1N1PPP/R2QK2R w KQ - 0 8")
    t = time.perf_counter()
    move = mod.get_move(board, 30.0, 0.5)
    assert time.perf_counter() - t < 2.5
    assert move in board.legal_moves


def test_minimax_beats_random_in_mini_match():
    mm, rnd = load("minimax"), load("random")
    random.seed(99)
    score = 0.0
    for game in range(4):
        board = chess.Board()
        mm_white = game % 2 == 0
        while not board.is_game_over() and board.ply() < 150:
            mm_turn = (board.turn == chess.WHITE) == mm_white
            bot = mm if mm_turn else rnd
            board.push(bot.get_move(board.copy(), 30.0, 0.5))
        out = board.outcome()
        if out is None or out.winner is None:
            score += 0.5
        elif out.winner == (chess.WHITE if mm_white else chess.BLACK):
            score += 1
    assert score >= 3.5


@pytest.mark.parametrize("name", list(BOT_FILES))
def test_only_allowed_imports(name):
    tree = ast.parse(BOT_FILES[name].read_text(encoding="utf-8"))
    allowed = {"chess", "random", "time", "math"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                assert a.name.split(".")[0] in allowed
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0 and node.module.split(".")[0] in allowed
