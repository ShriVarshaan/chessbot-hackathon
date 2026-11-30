"""Tests for the tournament state machine (no real games: results are scripted)."""
import zlib

import chess.pgn
import io
import pytest

from arena.models import (
    GameResult, GameStatus, RoundEntry, Stage, Team, TimeControl, Termination,
)
from arena.store import Store
from arena.tournament import (
    Tournament, TournamentError, forfeit_pgn, forfeit_result,
)

DRAW = "1/2-1/2"


def make_cfg(swiss_rounds=4, seed=20261129, **time_over):
    time = {"base": 30.0, "increment": 0.5, "ply_cap": 150,
            "armageddon_white_base": 30.0, "armageddon_black_base": 20.0}
    time.update(time_over)
    return {"tournament": {"seed": seed, "swiss_rounds": swiss_rounds,
                           "knockout_size": 8, "bye_points": 1.0},
            "time": time}


def make(tmp_path, ids, swiss_rounds=4, names=None, sub="db", **time_over):
    """Store with teams inserted directly (draw_order = position) and a Tournament."""
    store = Store(tmp_path / sub)
    for i, tid in enumerate(ids):
        store.add_team(Team(tid, (names or {}).get(tid, tid.upper()), i))
    return store, Tournament(store, make_cfg(swiss_rounds, **time_over))


def finish(store, t, spec, result=DRAW, term=None):
    """Record a scripted result for `spec` and tell the tournament."""
    if term is None:
        term = Termination.CHECKMATE if result != DRAW else Termination.THREEFOLD
    res = GameResult(spec.game_id, spec.white, spec.black, result, term, 40, 10.0, 10.0)
    store.record_result(res, f'[Result "{result}"]\n\n{result}\n', {})
    t.on_result(res)
    return res


def white_wins(spec):
    return "1-0"


def queued(store):
    return [s for s, _ in store.games(status=GameStatus.QUEUED)]


def play_all(store, t, outcome):
    """Play every queued game once with outcome(spec) -> result string."""
    specs = queued(store)
    for s in specs:
        finish(store, t, s, outcome(s))
    return specs


def team_wins(winner_ids):
    """Outcome function: the team in `winner_ids` wins; otherwise a draw."""
    def f(spec):
        if spec.white in winner_ids and spec.black not in winner_ids:
            return "1-0"
        if spec.black in winner_ids and spec.white not in winner_ids:
            return "0-1"
        return DRAW
    return f


# ---------------------------------------------------------------- register

def test_register_assigns_seeded_shuffle_of_sorted_ids(tmp_path):
    store = Store(tmp_path / "db")
    t = Tournament(store, make_cfg())
    teams = t.register([("c", "C"), ("a", "A"), ("f", "F"), ("b", "B"), ("e", "E"), ("d", "D")])
    # random.Random(20261129).shuffle(['a'..'f']) == ['b','e','f','c','d','a']
    assert {x.team_id: x.draw_order for x in store.teams()} == {
        "b": 0, "e": 1, "f": 2, "c": 3, "d": 4, "a": 5}
    assert [x.team_id for x in teams] == ["b", "e", "f", "c", "d", "a"]
    assert store.teams()[0] == Team("b", "B", 0, None)


def test_register_is_idempotent_and_keeps_snapshot_and_dq(tmp_path):
    store = Store(tmp_path / "db")
    t = Tournament(store, make_cfg())
    t.register([("a", "A"), ("b", "B"), ("c", "C")])
    before = {x.team_id: x.draw_order for x in store.teams()}
    store.set_snapshot("a", "/snap/a")
    store.set_disqualified("b", "x")
    t.register([("c", "C"), ("b", "Bee"), ("a", "A")])
    after = {x.team_id: x for x in store.teams()}
    assert {k: v.draw_order for k, v in after.items()} == before
    assert after["a"].snapshot == "/snap/a"
    assert after["b"].name == "Bee"
    assert store.disqualified() == {"b": "x"}


def test_register_rejects_bad_slug_and_duplicates(tmp_path):
    store = Store(tmp_path / "db")
    t = Tournament(store, make_cfg())
    with pytest.raises(TournamentError):
        t.register([("Bad Id", "x")])
    with pytest.raises(TournamentError):
        t.register([("a", "A"), ("a", "A2")])


def test_register_new_team_after_start_is_refused(tmp_path):
    store, t = make(tmp_path, ["a", "b"])
    t.advance()
    with pytest.raises(TournamentError):
        t.register([("a", "A"), ("z", "Z")])


# ---------------------------------------------------------------- phase and round 1

def test_phase_and_current_before_start(tmp_path):
    store, t = make(tmp_path, ["a", "b", "c", "d"])
    assert t.phase() == "setup"
    assert t.current() == (Stage.SWISS, 0)
    assert t.champion() is None


def test_round_one_pairs_by_draw_order_dutch_and_names_games(tmp_path):
    store, t = make(tmp_path, ["a", "b", "c", "d", "e", "f"])
    specs = t.advance()
    # 6 teams, equal scores: top half vs bottom half -> (a,d) (b,e) (c,f); hi is White in G1 of round 1
    assert [(s.game_id, s.white, s.black) for s in specs] == [
        ("S1-B1-G1", "a", "d"), ("S1-B1-G2", "d", "a"),
        ("S1-B2-G1", "b", "e"), ("S1-B2-G2", "e", "b"),
        ("S1-B3-G1", "c", "f"), ("S1-B3-G2", "f", "c"),
    ]
    s0 = specs[0]
    assert (s0.stage, s0.round, s0.match_id, s0.opening_index) == (Stage.SWISS, 1, "S1-B1", 1)
    assert (s0.tc_white, s0.tc_black, s0.ply_cap, s0.armageddon) == (
        TimeControl(30.0, 0.5), TimeControl(30.0, 0.5), 150, False)
    assert store.load_round(Stage.SWISS, 1) == {
        "pairings": [["a", "d"], ["b", "e"], ["c", "f"]], "bye": None}
    assert t.phase() == "swiss"
    assert t.current() == (Stage.SWISS, 1)
    assert store.get_control()["phase"] == "swiss"


def test_advance_is_idempotent_while_round_is_open(tmp_path):
    store, t = make(tmp_path, ["a", "b", "c", "d"])
    assert len(t.advance()) == 4
    assert t.advance() == []
    assert len(store.games()) == 4


def test_specs_follow_config_time_control_and_ply_cap(tmp_path):
    store, t = make(tmp_path, ["a", "b"], base=12.0, increment=0.1, ply_cap=77)
    s = t.advance()[0]
    assert (s.tc_white, s.tc_black, s.ply_cap) == (TimeControl(12.0, 0.1), TimeControl(12.0, 0.1), 77)


def test_odd_field_gives_lowest_ranked_the_bye_and_counts_it_at_once(tmp_path):
    store, t = make(tmp_path, ["a", "b", "c"])
    specs = t.advance()
    assert [s.game_id for s in specs] == ["S1-B1-G1", "S1-B1-G2"]
    assert store.load_round(Stage.SWISS, 1) == {"pairings": [["a", "b"]], "bye": "c"}
    assert t.round_entries() == [RoundEntry("c", 1, None, 1.0, False, 0)]


def test_stored_round_is_never_repaired(tmp_path):
    store, t = make(tmp_path, ["a", "b", "c", "d"])
    store.save_round(Stage.SWISS, 1, {"pairings": [["d", "a"], ["c", "b"]], "bye": None})
    specs = t.advance()
    assert [(s.game_id, s.white, s.black) for s in specs] == [
        ("S1-B1-G1", "d", "a"), ("S1-B1-G2", "a", "d"),
        ("S1-B2-G1", "c", "b"), ("S1-B2-G2", "b", "c")]


def test_next_round_waits_for_every_game(tmp_path):
    store, t = make(tmp_path, ["a", "b", "c", "d"])
    specs = t.advance()
    for s in specs[:-1]:
        finish(store, t, s)
        assert t.advance() == []
    assert store.load_round(Stage.SWISS, 2) is None
    finish(store, t, specs[-1])
    r2 = t.advance()
    assert len(r2) == 4 and {s.round for s in r2} == {2}
    assert t.current() == (Stage.SWISS, 2)


def test_swiss_openings_wrap_after_ten(tmp_path):
    store, t = make(tmp_path, ["a", "b"], swiss_rounds=12)
    for r in (10, 11, 12):
        store.save_round(Stage.SWISS, r, {"pairings": [["a", "b"]], "bye": None})
    got = {s.round: s.opening_index for s in t.advance()}
    assert got == {10: 10, 11: 1, 12: 2}


def test_advance_repairs_a_round_whose_games_were_never_added(tmp_path):
    store, t = make(tmp_path, ["a", "b", "c", "d"])
    store.save_round(Stage.SWISS, 1, {"pairings": [["a", "c"], ["b", "d"]], "bye": None})
    assert len(store.games()) == 0          # crash between save_round and add_games
    assert len(t.advance()) == 4
    assert t.advance() == []


def test_pairing_needs_two_eligible_teams(tmp_path):
    store, t = make(tmp_path, ["a"])
    with pytest.raises(TournamentError):
        t.advance()


def test_on_result_requires_a_recorded_result(tmp_path):
    store, t = make(tmp_path, ["a", "b"])
    s = t.advance()[0]
    res = GameResult(s.game_id, s.white, s.black, DRAW, Termination.THREEFOLD, 40, 1.0, 1.0)
    with pytest.raises(TournamentError):
        t.on_result(res)


# ---------------------------------------------------------------- round entries

def test_bye_is_one_point_unplayed_and_never_repeated(tmp_path):
    # Round 1: a-b draw twice, c has the bye. All three then sit on 1.0; c ranks last by
    # Sonneborn-Berger (its bye adds 0) but already had a bye, so round 2's bye goes to b.
    store, t = make(tmp_path, ["a", "b", "c"], swiss_rounds=2)
    t.advance()
    play_all(store, t, lambda s: DRAW)
    assert t.round_entries() == [
        RoundEntry("a", 1, "b", 1.0, True, 0),
        RoundEntry("b", 1, "a", 1.0, True, 0),
        RoundEntry("c", 1, None, 1.0, False, 0),
    ]
    assert [r.team_id for r in t.standings()] == ["a", "b", "c"]
    t.advance()
    assert store.load_round(Stage.SWISS, 2) == {"pairings": [["c", "a"]], "bye": "b"}
    ents = [e for e in t.round_entries() if e.round == 2]
    assert ents == [RoundEntry("b", 2, None, 1.0, False, 0)]


def test_entries_only_appear_when_the_round_is_complete(tmp_path):
    store, t = make(tmp_path, ["a", "b", "c", "d"])
    specs = t.advance()
    finish(store, t, specs[0], "1-0")
    assert t.round_entries() == []
    finish(store, t, specs[1], "0-1")      # a won both games against c
    finish(store, t, specs[2], DRAW)
    assert t.round_entries() == []
    finish(store, t, specs[3], DRAW)
    # round 1 pairs (a,c) (b,d); a beat c twice; b-d drew twice
    assert t.round_entries() == [
        RoundEntry("a", 1, "c", 2.0, True, 2),
        RoundEntry("c", 1, "a", 0.0, True, 0),
        RoundEntry("b", 1, "d", 1.0, True, 0),
        RoundEntry("d", 1, "b", 1.0, True, 0),
    ]


def test_resume_with_a_second_tournament_object_is_identical(tmp_path):
    store, t = make(tmp_path, ["a", "b", "c", "d"], swiss_rounds=3)
    t.advance()
    play_all(store, t, team_wins({"a", "b"}))
    t.advance()
    r2 = queued(store)
    finish(store, t, r2[0], "1-0")                      # mid round 2
    store2 = Store(tmp_path / "db")                     # same directory, fresh handle
    t2 = Tournament(store2, make_cfg(3))
    assert t2.advance() == []
    assert queued(store2) == queued(store) == r2[1:]
    assert t2.standings() == t.standings()
    assert t2.round_entries() == t.round_entries()
    assert t2.current() == t.current() == (Stage.SWISS, 2)
    assert t2.phase() == "swiss"


# ---------------------------------------------------------------- forfeit helpers

def test_forfeit_result_and_minimal_pgn():
    r = forfeit_result("S1-B1-G2", "a", "d", "a", "team d disqualified")
    assert r == GameResult("S1-B1-G2", "d", "a", "0-1", Termination.FORFEIT, 0, 0.0, 0.0,
                           "team d disqualified")
    assert forfeit_result("X-G1", "a", "a", "d").result == "1-0"
    with pytest.raises(ValueError):
        forfeit_result("X-G1", "zz", "a", "d")
    pgn = forfeit_pgn(r)
    assert '[Termination "forfeit"]' in pgn and '[Result "0-1"]' in pgn
    game = chess.pgn.read_game(io.StringIO(pgn))
    assert game.headers["Result"] == "0-1"
    assert game.headers["White"] == "d" and game.headers["Black"] == "a"
