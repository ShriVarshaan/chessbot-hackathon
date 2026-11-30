"""Opening book (exact lines from the T01 brief)."""
import chess
import pytest

from harness.openings import OPENINGS, Opening, opening_moves

EXPECTED = [
    ("Italian Game", "e2e4 e7e5 g1f3 b8c6 f1c4 f8c5"),
    ("Ruy Lopez", "e2e4 e7e5 g1f3 b8c6 f1b5 a7a6"),
    ("Sicilian, Open", "e2e4 c7c5 g1f3 d7d6 d2d4 c5d4"),
    ("French Defence", "e2e4 e7e6 d2d4 d7d5"),
    ("Caro-Kann Defence", "e2e4 c7c6 d2d4 d7d5"),
    ("Queen's Gambit Declined", "d2d4 d7d5 c2c4 e7e6"),
    ("Slav Defence", "d2d4 d7d5 c2c4 c7c6"),
    ("King's Indian Defence", "d2d4 g8f6 c2c4 g7g6 b1c3 f8g7"),
    ("English Opening", "c2c4 e7e5 b1c3 g8f6"),
    ("London System", "d2d4 d7d5 c1f4 g8f6 e2e3 e7e6"),
]


def test_exactly_ten_openings_in_order():
    assert [(o.name, " ".join(o.uci)) for o in OPENINGS] == EXPECTED


def test_opening_fields():
    o = OPENINGS[0]
    assert isinstance(o, Opening)
    assert isinstance(o.uci, tuple)
    assert isinstance(o.eco, str) and len(o.eco) == 3 and o.eco[0] in "ABCDE"


@pytest.mark.parametrize("index", range(1, 11))
def test_each_line_is_legal_and_4_to_6_plies(index):
    moves = opening_moves(index)
    assert 4 <= len(moves) <= 6
    board = chess.Board()
    for uci in moves:
        move = chess.Move.from_uci(uci)
        assert move in board.legal_moves, (index, uci)
        board.push(move)


def test_index_zero_is_start_position():
    assert opening_moves(0) == ()


def test_index_maps_to_openings_list():
    assert opening_moves(1) == ("e2e4", "e7e5", "g1f3", "b8c6", "f1c4", "f8c5")
    assert opening_moves(10) == ("d2d4", "d7d5", "c1f4", "g8f6", "e2e3", "e7e6")


@pytest.mark.parametrize("bad", [-1, 11, 100])
def test_out_of_range_index_raises(bad):
    with pytest.raises(ValueError):
        opening_moves(bad)
