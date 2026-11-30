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


# ---------------------------------------------------------------- disqualify (swiss)

def status_of(store, gid):
    return {s.game_id: st for s, st in store.games()}[gid]


def result_of(store, gid):
    return {r.game_id: r for r in store.results()}[gid]


def test_dq_before_round_one_excludes_the_team_from_pairing(tmp_path):
    store, t = make(tmp_path, ["a", "b", "c", "d"])
    assert t.disqualify("d", "no show") == []
    t.advance()
    assert store.load_round(Stage.SWISS, 1) == {"pairings": [["a", "b"]], "bye": "c"}
    assert store.disqualified() == {"d": "no show"}


def test_dq_unknown_team_is_an_error(tmp_path):
    store, t = make(tmp_path, ["a", "b"])
    with pytest.raises(TournamentError):
        t.disqualify("zz", "x")


def test_dq_before_round_two_keeps_past_results_and_listing(tmp_path):
    store, t = make(tmp_path, ["a", "b", "c", "d"], swiss_rounds=2)
    t.advance()
    play_all(store, t, team_wins({"a"}))     # round 1: (a,c): a wins twice; (b,d): two draws
    assert t.disqualify("c", "rule breach") == []
    t.advance()
    # round 2 ranking a(2) b(1) d(1): d is lowest, takes the bye; a-b with b White
    assert store.load_round(Stage.SWISS, 2) == {"pairings": [["b", "a"]], "bye": "d"}
    # the DQ'd team's completed round-1 game still counts for its opponent, and it stays listed
    r1 = [e for e in t.round_entries() if e.round == 1]
    assert RoundEntry("a", 1, "c", 2.0, True, 2) in r1
    assert RoundEntry("c", 1, "a", 0.0, True, 0) in r1
    last = t.standings()[-1]
    assert (last.team_id, last.rank, last.score) == ("c", 4, 0.0)


def test_dq_after_round_three_is_paired_turns_queued_games_into_forfeit_wins(tmp_path):
    store, t = make(tmp_path, ["a", "b", "c", "d"], swiss_rounds=3)
    t.advance()
    play_all(store, t, lambda s: DRAW)                  # round 1: (a,c) (b,d)
    t.advance()
    assert store.load_round(Stage.SWISS, 2) == {"pairings": [["b", "a"], ["d", "c"]], "bye": None}
    play_all(store, t, lambda s: DRAW)
    t.advance()
    assert store.load_round(Stage.SWISS, 3) == {"pairings": [["a", "d"], ["c", "b"]], "bye": None}

    affected = t.disqualify("a", "plagiarism")
    assert affected == ["S3-B1-G1", "S3-B1-G2"]
    g1, g2 = result_of(store, "S3-B1-G1"), result_of(store, "S3-B1-G2")
    assert (g1.result, g1.termination, g1.white, g1.black) == ("0-1", Termination.FORFEIT, "a", "d")
    assert (g2.result, g2.termination, g2.white, g2.black) == ("1-0", Termination.FORFEIT, "d", "a")
    assert "plagiarism" in g1.detail
    assert status_of(store, "S3-B1-G1") is GameStatus.DONE
    pgn = (store.dir / "pgn" / "S3-B1-G1.pgn").read_text()
    assert '[Termination "forfeit"]' in pgn and '[Result "0-1"]' in pgn
    assert "plagiarism" in (store.dir / "games" / "S3-B1-G1.json").read_text()
    assert [s.game_id for s in queued(store)] == ["S3-B2-G1", "S3-B2-G2"]

    play_all(store, t, lambda s: DRAW)                  # the other board is a normal draw pair
    r3 = [e for e in t.round_entries() if e.round == 3]
    assert r3 == [
        RoundEntry("a", 3, "d", 0.0, False, 0), RoundEntry("d", 3, "a", 2.0, False, 0),
        RoundEntry("c", 3, "b", 1.0, True, 0), RoundEntry("b", 3, "c", 1.0, True, 0)]
    rows = t.standings()
    # Final scores: d 4, b 3, c 3, a 2.  d's forfeit round is unplayed, so it counts as a virtual
    # opponent with d's own score: Buchholz d = 3 (b) + 3 (c) + 4 = 10, not 3 + 3 + 2.
    assert [(r.team_id, r.score, r.buchholz) for r in rows] == [
        ("d", 4.0, 10.0), ("b", 3.0, 9.0), ("c", 3.0, 9.0), ("a", 2.0, 8.0)]
    assert [r.rank for r in rows] == [1, 2, 3, 4]
    # the disqualified team is left out of the knockout seeds: 3 seeds -> semi-finals, d has a bye
    specs = t.advance()
    assert store.load_round(Stage.QF, 0) == {"seeds": ["d", "b", "c"]}
    assert [s.game_id for s in specs] == ["SF2-G1", "SF2-G2"]
    assert (specs[0].white, specs[0].black) == ("b", "c")


def test_dq_with_void_gives_past_opponents_the_bye_value(tmp_path):
    store, t = make(tmp_path, ["a", "b", "c", "d", "e", "f"], swiss_rounds=2)
    t.advance()                                          # (a,d) (b,e) (c,f), hi White
    play_all(store, t, team_wins({"a", "f"}))            # a beats d, b-e draw, f beats c
    assert [(r.team_id, r.score) for r in t.standings()][:2] == [("a", 2.0), ("f", 2.0)]

    affected = t.disqualify("a", "cheated", void=True)
    assert affected == ["S1-B1-G1", "S1-B1-G2"]
    assert status_of(store, "S1-B1-G1") is GameStatus.VOID
    assert status_of(store, "S1-B1-G2") is GameStatus.VOID
    assert t.round_entries() == [
        RoundEntry("a", 1, None, 0.0, False, 0), RoundEntry("d", 1, None, 1.0, False, 0),
        RoundEntry("b", 1, "e", 1.0, True, 0), RoundEntry("e", 1, "b", 1.0, True, 0),
        RoundEntry("c", 1, "f", 0.0, True, 0), RoundEntry("f", 1, "c", 2.0, True, 2)]
    # f 2.0 (B 0). b, e, d on 1.0 with B 1 each; SB b = e = 1, d = 0 (unplayed).
    # c 0.0 (B 2, it lost to f), a 0.0 (B 0).
    assert [(r.team_id, r.score, r.buchholz, r.sonneborn_berger) for r in t.standings()] == [
        ("f", 2.0, 0.0, 0.0), ("b", 1.0, 1.0, 1.0), ("e", 1.0, 1.0, 1.0),
        ("d", 1.0, 1.0, 0.0), ("c", 0.0, 2.0, 0.0), ("a", 0.0, 0.0, 0.0)]

    t.advance()
    assert store.load_round(Stage.SWISS, 2) == {
        "pairings": [["f", "b"], ["d", "e"]], "bye": "c"}


def test_dq_with_void_and_an_unstarted_game_still_voids_the_pairing(tmp_path):
    store, t = make(tmp_path, ["a", "b", "c", "d"], swiss_rounds=2)
    t.advance()                                          # (a,c) (b,d)
    finish(store, t, queued(store)[0], "1-0")            # S1-B1-G1 played, G2 still queued
    affected = t.disqualify("c", "x", void=True)
    assert affected == ["S1-B1-G1", "S1-B1-G2"]
    assert status_of(store, "S1-B1-G1") is GameStatus.VOID
    assert status_of(store, "S1-B1-G2") is GameStatus.DONE      # forfeit win for a
    play_all(store, t, lambda s: DRAW)
    assert [e for e in t.round_entries() if e.team_id in ("a", "c")] == [
        RoundEntry("a", 1, None, 1.0, False, 0), RoundEntry("c", 1, None, 0.0, False, 0)]


def test_dq_returns_running_games_and_scheduler_forfeit_completes_the_round(tmp_path):
    store, t = make(tmp_path, ["a", "b", "c", "d"], swiss_rounds=2)
    t.advance()
    running = store.claim_next(1)[0]
    assert running.game_id == "S1-B1-G1"
    affected = t.disqualify("a", "x")
    assert affected == ["S1-B1-G1", "S1-B1-G2"]
    assert status_of(store, "S1-B1-G1") is GameStatus.RUNNING     # left to the scheduler
    assert status_of(store, "S1-B1-G2") is GameStatus.DONE
    res = forfeit_result("S1-B1-G1", "c", running.white, running.black, "x")
    store.record_result(res, forfeit_pgn(res), {"reason": "x"})
    t.on_result(res)
    play_all(store, t, lambda s: DRAW)
    assert RoundEntry("c", 1, "a", 2.0, False, 0) in t.round_entries()
    assert len(t.advance()) == 2 and store.load_round(Stage.SWISS, 2)["bye"] == "d"


def test_advance_finishes_forfeits_a_crash_left_undone(tmp_path):
    store, t = make(tmp_path, ["a", "b", "c", "d"], swiss_rounds=2)
    t.advance()
    store.set_disqualified("a", "crashed before forfeiting")
    t.advance()
    assert result_of(store, "S1-B1-G1").termination is Termination.FORFEIT
    assert result_of(store, "S1-B1-G2").termination is Termination.FORFEIT
    assert [s.game_id for s in queued(store)] == ["S1-B2-G1", "S1-B2-G2"]


# ---------------------------------------------------------------- rerun

def test_rerun_while_round_is_open_voids_then_requeues_and_standings_follow(tmp_path):
    store, t = make(tmp_path, ["a", "b", "c", "d"], swiss_rounds=3)
    t.advance()
    play_all(store, t, team_wins({"a"}))                 # a beats c twice; b-d draw twice
    assert [(r.team_id, r.score) for r in t.standings()] == [
        ("a", 2.0), ("b", 1.0), ("d", 1.0), ("c", 0.0)]
    t.rerun("S1-B1-G1")                                  # round 2 not paired yet
    assert status_of(store, "S1-B1-G1") is GameStatus.QUEUED
    assert [r.game_id for r in store.results()] == ["S1-B1-G2", "S1-B2-G1", "S1-B2-G2"]
    assert t.round_entries() == []                       # round 1 is open again
    assert [(r.team_id, r.score) for r in t.standings()] == [
        ("a", 0.0), ("b", 0.0), ("c", 0.0), ("d", 0.0)]
    assert t.advance() == []                             # round 2 must wait
    finish(store, t, queued(store)[0], DRAW)             # re-played: a drew G1, still won G2
    assert [(r.team_id, r.score) for r in t.standings()] == [
        ("a", 1.5), ("b", 1.0), ("d", 1.0), ("c", 0.5)]


def test_rerun_is_refused_once_the_next_round_is_paired_unless_forced(tmp_path):
    store, t = make(tmp_path, ["a", "b", "c", "d"], swiss_rounds=3)
    t.advance()
    play_all(store, t, lambda s: DRAW)
    t.advance()
    before = store.load_round(Stage.SWISS, 2)
    with pytest.raises(TournamentError, match="later"):
        t.rerun("S1-B1-G1")
    assert status_of(store, "S1-B1-G1") is GameStatus.DONE
    t.rerun("S1-B1-G1", force=True)
    assert status_of(store, "S1-B1-G1") is GameStatus.QUEUED
    assert store.load_round(Stage.SWISS, 2) == before       # later pairings are kept
    assert t.advance() == []


def test_rerun_only_from_done_or_needs_admin(tmp_path):
    store, t = make(tmp_path, ["a", "b", "c", "d"])
    t.advance()
    with pytest.raises(TournamentError):                    # queued
        t.rerun("S1-B1-G1")
    with pytest.raises(TournamentError):                    # unknown
        t.rerun("S9-B9-G1")
    store.claim_next(1)
    with pytest.raises(TournamentError):                    # running
        t.rerun("S1-B1-G1")
    store.mark_aborted("S1-B1-G1", "docker died")
    store.mark_aborted("S1-B1-G1", "docker died")
    assert store.mark_aborted("S1-B1-G1", "docker died") is GameStatus.NEEDS_ADMIN
    t.rerun("S1-B1-G1")
    assert status_of(store, "S1-B1-G1") is GameStatus.QUEUED


def test_rerun_of_a_disqualified_teams_game_is_refused(tmp_path):
    store, t = make(tmp_path, ["a", "b", "c", "d"])
    t.advance()
    t.disqualify("a", "x")
    with pytest.raises(TournamentError, match="disqualified"):
        t.rerun("S1-B1-G1", force=True)


# ---------------------------------------------------------------- knockout

def to_knockout(tmp_path, ids, outcome, **kw):
    """One Swiss round (`outcome` scripts it), then advance into the knockout."""
    store, t = make(tmp_path, ids, swiss_rounds=1, **kw)
    t.advance()
    play_all(store, t, outcome)
    return store, t, t.advance()


def ids_of(specs):
    return [s.game_id for s in specs]


def match(t, mid):
    return {m.match_id: m for m in t.bracket()}[mid]


EIGHT = ["a", "b", "c", "d", "e", "f", "g", "h"]
HI = {"a", "b", "c", "d"}


def test_eight_teams_seed_one_v_eight_and_create_all_quarter_final_games(tmp_path):
    # Round 1 pairs (a,e) (b,f) (c,g) (d,h); a-d win everything.
    # Standings: a b c d (Buchholz 0) then e f g h (Buchholz 2) -> seeds in that order.
    store, t, specs = to_knockout(tmp_path, EIGHT, team_wins(HI))
    assert store.load_round(Stage.QF, 0) == {"seeds": EIGHT}
    assert ids_of(specs) == [
        "QF1-G1", "QF1-G2", "QF2-G1", "QF2-G2", "QF3-G1", "QF3-G2", "QF4-G1", "QF4-G2"]
    # 1v8, 4v5, 2v7, 3v6; the high seed is White in G1
    assert [(s.white, s.black) for s in specs[::2]] == [
        ("a", "h"), ("d", "e"), ("b", "g"), ("c", "f")]
    assert [(s.white, s.black) for s in specs[1::2]] == [
        ("h", "a"), ("e", "d"), ("g", "b"), ("f", "c")]
    q = specs[0]
    assert (q.stage, q.round, q.match_id, q.opening_index, q.armageddon) == (
        Stage.QF, 1, "QF1", 5, False)
    assert t.phase() == "knockout" and t.current() == (Stage.QF, 1)
    assert t.advance() == []


def test_armageddon_is_enqueued_exactly_once_and_black_high_seed_draw_advances(tmp_path):
    store, t, _ = to_knockout(tmp_path, EIGHT, team_wins(HI))

    def qf(spec):
        return DRAW if spec.match_id == "QF1" else team_wins(HI)(spec)

    first = queued(store)
    finish(store, t, first[0], qf(first[0]))                 # QF1-G1 drawn
    assert t.advance() == []                                 # one game is not a tied match
    for s in first[1:]:
        finish(store, t, s, qf(s))
    arm = t.advance()
    assert len(arm) == 1
    a = arm[0]
    assert (a.game_id, a.match_id, a.white, a.black, a.opening_index, a.armageddon, a.stage,
            a.round) == ("QF1-ARM", "QF1", "h", "a", 9, True, Stage.QF, 1)
    assert (a.tc_white, a.tc_black) == (TimeControl(30.0, 0.5), TimeControl(20.0, 0.5))
    assert t.advance() == []                                 # exactly once
    assert [s.game_id for s, _ in store.games() if s.game_id == "QF1-ARM"] == ["QF1-ARM"]
    assert match(t, "QF1").winner is None
    assert t.current() == (Stage.QF, 1)
    with pytest.raises(TournamentError, match="Armageddon"):
        t.rerun("QF1-G1")

    finish(store, t, a, DRAW)                                # draw -> Black (the high seed a)
    assert match(t, "QF1").winner == "a"
    sf = t.advance()
    # QF winners a, d, b, c -> SF1 a v d, SF2 b v c (high seed White in G1), opening 6
    assert ids_of(sf) == ["SF1-G1", "SF1-G2", "SF2-G1", "SF2-G2"]
    assert [(s.white, s.black, s.opening_index, s.round) for s in sf[::2]] == [
        ("a", "d", 6, 2), ("b", "c", 6, 2)]
    assert t.current() == (Stage.SF, 2)


def test_six_teams_top_two_get_quarter_final_byes(tmp_path):
    # Round 1 pairs (a,d) (b,e) (c,f); a-c win -> seeds a b c d e f (Buchholz 0 then 2).
    store, t, specs = to_knockout(tmp_path, ["a", "b", "c", "d", "e", "f"],
                                  team_wins({"a", "b", "c"}))
    assert ids_of(specs) == ["QF2-G1", "QF2-G2", "QF4-G1", "QF4-G2"]
    assert [(s.white, s.black) for s in specs[::2]] == [("d", "e"), ("c", "f")]
    assert match(t, "QF1").winner == "a" and match(t, "QF3").winner == "b"
    assert match(t, "QF1").low_seed is None
    play_all(store, t, team_wins({"d", "c"}))
    sf = t.advance()
    assert [(s.game_id, s.white, s.black) for s in sf[::2]] == [
        ("SF1-G1", "a", "d"), ("SF2-G1", "b", "c")]


def test_dq_in_the_knockout_advances_the_opponent_and_forfeits_remaining_games(tmp_path):
    # Round 1 pairs (a,c) (b,d); a and b win. Seeds a b c d -> SF1 a v d, SF2 b v c.
    store, t, specs = to_knockout(tmp_path, ["a", "b", "c", "d"], team_wins({"a", "b"}))
    assert ids_of(specs) == ["SF1-G1", "SF1-G2", "SF2-G1", "SF2-G2"]
    assert t.current() == (Stage.SF, 2)
    assert t.disqualify("d", "illegal collusion") == ["SF1-G1", "SF1-G2"]
    assert result_of(store, "SF1-G1").result == "1-0"        # a is White in G1
    assert result_of(store, "SF1-G2").result == "0-1"        # d was White; a (Black) wins
    assert result_of(store, "SF1-G2").termination is Termination.FORFEIT
    assert match(t, "SF1").winner == "a"
    assert t.advance() == []                                 # the final waits for SF2
    play_all(store, t, team_wins({"c"}))
    final = t.advance()
    assert [(s.game_id, s.white, s.black, s.opening_index) for s in final] == [
        ("F-G1", "a", "c", 7), ("F-G2", "c", "a", 7), ("F-G3", "a", "c", 8), ("F-G4", "c", "a", 8)]
    assert t.current() == (Stage.FINAL, 3)


def test_dq_mid_match_forfeits_the_rest_and_the_armageddon_too(tmp_path):
    store, t, _ = to_knockout(tmp_path, ["a", "b", "c", "d"], team_wins({"a", "b"}))
    finish(store, t, queued(store)[0], "0-1")                # SF1-G1: d beat a
    assert t.disqualify("d", "x") == ["SF1-G2"]
    # 1-1 now: the Armageddon is created by advance and forfeited at once, so nothing new to play
    assert t.advance() == []
    arm = result_of(store, "SF1-ARM")
    assert (arm.white, arm.black, arm.result, arm.termination) == (
        "d", "a", "0-1", Termination.FORFEIT)
    assert match(t, "SF1").winner == "a"
    assert [s.game_id for s in queued(store)] == ["SF2-G1", "SF2-G2"]


def test_a_team_dq_d_before_its_next_stage_exists_forfeits_that_match_on_creation(tmp_path):
    store, t, _ = to_knockout(tmp_path, ["a", "b", "c", "d"], team_wins({"a", "b"}))
    play_all(store, t, lambda s: "1-0" if s.white in ("a", "b") else "0-1")  # a and b win SFs
    t.disqualify("a", "x")                                   # all of a's games are done
    assert t.advance() == []                                 # F created and forfeited: b wins
    assert [r.result for r in store.results() if r.game_id.startswith("F-")] == [
        "0-1", "1-0", "0-1", "1-0"]
    assert t.champion() == "b"
    assert t.phase() == "done" and t.current() == (Stage.FINAL, 3)


def test_two_disqualified_finalists_do_not_deadlock_the_bracket(tmp_path):
    store, t, _ = to_knockout(tmp_path, ["a", "b", "c", "d"], team_wins({"a", "b"}))
    play_all(store, t, lambda s: "1-0" if s.white in ("a", "b") else "0-1")
    t.disqualify("a", "x")
    t.disqualify("b", "y")
    t.advance()
    assert t.champion() == "a"                               # high seed by convention


def test_forced_knockout_rerun_keeps_later_matches_and_refuses_without_force(tmp_path):
    store, t, _ = to_knockout(tmp_path, EIGHT, team_wins(HI))
    play_all(store, t, team_wins(HI))
    sf = t.advance()
    assert len(sf) == 4
    with pytest.raises(TournamentError, match="later"):
        t.rerun("QF1-G1")
    t.rerun("QF1-G1", force=True)
    t.rerun("QF1-G2", force=True)
    assert match(t, "QF1").winner is None
    finish(store, t, queued(store)[0], "0-1")                # h now beats a in G1 ...
    finish(store, t, queued(store)[0], "1-0")                # ... and in G2 (h is White)
    assert match(t, "QF1").winner == "h"
    assert (match(t, "SF1").high_seed, match(t, "SF1").low_seed) == ("a", "d")   # kept
    assert t.advance() == []


def test_champion_after_the_final_with_a_tie_going_to_armageddon(tmp_path):
    store, t, _ = to_knockout(tmp_path, ["a", "b", "c", "d"], team_wins({"a", "b"}))
    play_all(store, t, lambda s: "1-0" if s.white in ("a", "b") else "0-1")   # a, b win SFs
    final = t.advance()
    assert [(s.white, s.black) for s in final[::2]] == [("a", "b"), ("a", "b")]
    assert t.champion() is None and t.phase() == "knockout"
    for s in final:                                          # White wins every game: a 2, b 2
        finish(store, t, s, "1-0")
    arm = t.advance()
    assert ids_of(arm) == ["F-ARM"] and (arm[0].white, arm[0].black) == ("b", "a")
    finish(store, t, arm[0], "1-0")                          # White (b) wins the Armageddon
    assert t.champion() == "b"
    assert t.phase() == "done"
    assert t.advance() == []
    assert store.get_control()["phase"] == "done"


def test_display_standings_and_bracket_carry_team_names(tmp_path):
    names = {t: f"Team {t.upper()}" for t in "abcdef"}
    store, t, _ = to_knockout(tmp_path, list("abcdef"), team_wins({"a", "b", "c"}), names=names)
    rows = t.display_standings()
    assert rows[0] == {"rank": 1, "team_id": "a", "score": 2.0, "buchholz": 0.0,
                       "head_to_head": None, "sonneborn_berger": 0.0, "wins": 2,
                       "draw_order": 0, "name": "Team A"}
    assert [r["name"] for r in rows] == ["Team A", "Team B", "Team C", "Team D", "Team E", "Team F"]
    br = t.display_bracket()
    m = {x["match_id"]: x for x in br["matches"]}
    assert m["QF1"] == {"match_id": "QF1", "stage": "qf", "high_seed": "a", "high_name": "Team A",
                        "low_seed": None, "low_name": None, "score": [0.0, 0.0], "winner": "a"}
    assert (m["QF2"]["high_name"], m["QF2"]["low_name"]) == ("Team D", "Team E")
    assert m["SF1"]["high_name"] is None


def test_display_bracket_is_none_before_the_knockout(tmp_path):
    store, t = make(tmp_path, ["a", "b"])
    assert t.display_bracket() is None and t.bracket() is None


def test_knockout_uses_configured_time_controls(tmp_path):
    store, t, specs = to_knockout(tmp_path, ["a", "b", "c", "d"], team_wins({"a", "b"}),
                                  base=10.0, increment=0.25, ply_cap=99,
                                  armageddon_white_base=11.0, armageddon_black_base=7.0)
    assert (specs[0].tc_white, specs[0].ply_cap) == (TimeControl(10.0, 0.25), 99)
    finish(store, t, specs[0], DRAW)
    finish(store, t, specs[1], DRAW)
    play_all(store, t, team_wins({"b"}))
    arm = t.advance()[0]
    assert (arm.game_id, arm.tc_white, arm.tc_black, arm.ply_cap) == (
        "SF1-ARM", TimeControl(11.0, 0.25), TimeControl(7.0, 0.25), 99)


def test_two_eligible_teams_play_straight_to_the_final(tmp_path):
    store, t, specs = to_knockout(tmp_path, ["a", "b"], team_wins({"a"}))
    assert [(s.game_id, s.white, s.black) for s in specs] == [
        ("F-G1", "a", "b"), ("F-G2", "b", "a"), ("F-G3", "a", "b"), ("F-G4", "b", "a")]
    play_all(store, t, team_wins({"a"}))
    assert t.champion() == "a" and t.phase() == "done"


def test_knockout_needs_two_eligible_teams(tmp_path):
    store, t = make(tmp_path, ["a", "b", "c"], swiss_rounds=1)
    t.advance()
    play_all(store, t, lambda s: DRAW)
    t.disqualify("a", "x")
    t.disqualify("b", "y")
    with pytest.raises(TournamentError):
        t.advance()


# ---------------------------------------------------------------- full runs

FIFTEEN = [(f"team-{i:02d}", f"Team {i:02d}") for i in range(1, 16)]


def scripted(spec):
    """Pure function of the game id: 40% White wins, 40% Black wins, 20% draw."""
    k = zlib.crc32(spec.game_id.encode()) % 10
    return "1-0" if k < 4 else "0-1" if k < 8 else DRAW


def run_to_champion(tmp_path, sub, seed=20261129, outcome=scripted):
    store = Store(tmp_path / sub)
    t = Tournament(store, make_cfg(4, seed=seed))
    t.register(FIFTEEN)
    log = []
    for _ in range(40):
        if t.phase() == "done":
            break
        t.advance()
        specs = queued(store)
        assert specs, f"stuck in phase {t.phase()} at {t.current()}"
        for s in specs:
            res = finish(store, t, s, outcome(s))
            log.append((s.game_id, s.white, s.black, res.result))
    assert t.phase() == "done"
    return store, t, log


def test_full_fifteen_team_tournament(tmp_path):
    store, t, log = run_to_champion(tmp_path, "run")
    swiss = [(s, st) for s, st in store.games(stage=Stage.SWISS)]
    assert len(swiss) == 4 * 7 * 2
    assert all(st is GameStatus.DONE for _, st in swiss)
    rounds = {r: p for st, r, p in store.rounds() if st is Stage.SWISS}
    assert sorted(rounds) == [1, 2, 3, 4]
    byes = [p["bye"] for _, p in sorted(rounds.items())]
    assert None not in byes and len(set(byes)) == 4                  # a fresh team every round
    pairs = [frozenset(p) for r in rounds.values() for p in r["pairings"]]
    assert all(len(r["pairings"]) == 7 for r in rounds.values())
    assert len(pairs) == 28 and len(set(pairs)) == 28                # no rematch
    by_id = {s.game_id: s for s, _ in swiss}
    for r, payload in rounds.items():
        for board, (w, b) in enumerate(payload["pairings"], start=1):
            g1, g2 = by_id[f"S{r}-B{board}-G1"], by_id[f"S{r}-B{board}-G2"]
            assert (g1.white, g1.black) == (w, b) and (g2.white, g2.black) == (b, w)
            assert g1.opening_index == g2.opening_index == r
    # every team has exactly 4 round entries, and the bye entries are 1.0 unplayed
    entries = t.round_entries()
    assert len(entries) == 15 * 4
    for e in entries:
        if e.opponent is None:
            assert (e.points, e.played) == (1.0, False) and e.team_id == byes[e.round - 1]
    # 56 games worth one point each plus four byes
    assert sum(r.score for r in t.standings()) == 60.0
    assert [r.rank for r in t.standings()] == list(range(1, 16))

    seeds = store.load_round(Stage.QF, 0)["seeds"]
    assert seeds == [r.team_id for r in t.standings()][:8]

    # knockout shape: 8 QF + 4 SF + 4 F games, plus an Armageddon exactly for tied matches
    ko = {s.game_id: s for s, _ in store.games() if s.stage is not Stage.SWISS}
    regular = [g for g in ko if not g.endswith("-ARM")]
    assert sorted(g for g in regular if g.startswith("QF")) == [
        f"QF{m}-G{g}" for m in range(1, 5) for g in (1, 2)]
    assert sorted(g for g in regular if g.startswith("SF")) == [
        f"SF{m}-G{g}" for m in (1, 2) for g in (1, 2)]
    assert sorted(g for g in regular if g.startswith("F-")) == [f"F-G{g}" for g in range(1, 5)]
    res = {r.game_id: r for r in store.results()}
    tied = set()
    for mid in ["QF1", "QF2", "QF3", "QF4", "SF1", "SF2", "F"]:
        games = sorted(g for g in regular if g.rsplit("-", 1)[0] == mid)
        high = ko[games[0]].white
        low = ko[games[0]].black
        hp = sum(res[g].points(high) for g in games)
        lp = sum(res[g].points(low) for g in games)
        if hp == lp:
            tied.add(mid)
    assert {g.rsplit("-", 1)[0] for g in ko if g.endswith("-ARM")} == tied
    assert all(ko[g].armageddon and ko[g].opening_index == 9 for g in ko if g.endswith("-ARM"))
    # QF opening 5, SF 6, F 7 and 8
    assert {ko[g].opening_index for g in regular if g.startswith("QF")} == {5}
    assert {ko[g].opening_index for g in regular if g.startswith("SF")} == {6}
    assert [ko[f"F-G{g}"].opening_index for g in range(1, 5)] == [7, 7, 8, 8]

    # the champion is the Final's winner, worked out here from the raw results
    fgames = [res[f"F-G{g}"] for g in range(1, 5)]
    high, low = ko["F-G1"].white, ko["F-G1"].black
    hp, lp = sum(g.points(high) for g in fgames), sum(g.points(low) for g in fgames)
    if hp != lp:
        expect = high if hp > lp else low
    else:
        arm = res["F-ARM"]
        expect = arm.white if arm.result == "1-0" else arm.black
    assert t.champion() == expect
    assert t.current() == (Stage.FINAL, 3)
    assert t.advance() == []


def test_same_seed_and_results_give_identical_event_logs_and_champion(tmp_path):
    store1, t1, log1 = run_to_champion(tmp_path, "one")
    store2, t2, log2 = run_to_champion(tmp_path, "two")
    assert log1 == log2 and len(log1) >= 56 + 16
    assert t1.champion() == t2.champion()
    assert [r.team_id for r in t1.standings()] == [r.team_id for r in t2.standings()]


def test_a_different_seed_changes_the_draw_and_so_the_event_log(tmp_path):
    _, _, log1 = run_to_champion(tmp_path, "one", seed=1)
    _, _, log2 = run_to_champion(tmp_path, "two", seed=2)
    assert log1[0][:3] != log2[0][:3] or log1 != log2


def test_resume_mid_run_gives_the_same_tournament_as_an_uninterrupted_one(tmp_path):
    ref_store, ref_t, ref_log = run_to_champion(tmp_path, "ref")
    store = Store(tmp_path / "interrupted")
    t = Tournament(store, make_cfg(4))
    t.register(FIFTEEN)
    t.advance()
    for s in queued(store)[:5]:
        finish(store, t, s, scripted(s))
    store.close()                                   # "kill" the runner mid round 1
    store = Store(tmp_path / "interrupted")         # restart: fresh handles everywhere
    t = Tournament(store, make_cfg(4))
    assert t.advance() == []
    log = []
    for _ in range(40):
        if t.phase() == "done":
            break
        t.advance()
        for s in queued(store):
            res = finish(store, t, s, scripted(s))
    assert t.champion() == ref_t.champion()
    assert [r.team_id for r in t.standings()] == [r.team_id for r in ref_t.standings()]
    assert {r.game_id: r.result for r in store.results()} == \
        {r.game_id: r.result for r in ref_store.results()}


def test_a_forced_rerun_reopens_a_match_and_its_old_armageddon_is_ignored_until_needed_again(tmp_path):
    store, t, _ = to_knockout(tmp_path, EIGHT, team_wins(HI))

    def qf(spec):
        return DRAW if spec.match_id == "QF1" else team_wins(HI)(spec)

    play_all(store, t, qf)
    arm = t.advance()[0]
    finish(store, t, arm, "1-0")                             # h (White) wins the Armageddon
    assert match(t, "QF1").winner == "h"
    t.rerun("QF1-G1", force=True)
    assert match(t, "QF1").winner is None                    # one regular game missing
    finish(store, t, queued(store)[0], DRAW)                 # same result again: 1-1 once more
    assert match(t, "QF1").winner == "h"                     # the recorded Armageddon counts again


def test_forfeit_wins_are_not_wins_over_the_board(tmp_path):
    store, t = make(tmp_path, ["a", "b", "c", "d"], swiss_rounds=2)
    t.advance()
    t.disqualify("a", "x")                                   # c wins S1-B1 by forfeit
    play_all(store, t, team_wins({"b"}))                     # b beats d twice over the board
    ents = {(e.team_id): e for e in t.round_entries()}
    assert ents["c"] == RoundEntry("c", 1, "a", 2.0, False, 0)
    assert ents["b"] == RoundEntry("b", 1, "d", 2.0, True, 2)


def test_tournament_forfeit_result_looks_up_the_colours(tmp_path):
    store, t = make(tmp_path, ["a", "b"])
    t.advance()
    r = t.forfeit_result("S1-B1-G2", "a", "why")
    assert (r.white, r.black, r.result, r.termination, r.detail) == (
        "b", "a", "0-1", Termination.FORFEIT, "why")
    with pytest.raises(TournamentError):
        t.forfeit_result("S1-B1-G2", "zz")
    with pytest.raises(TournamentError):
        t.forfeit_result("nope", "a")


def test_rerun_resumes_after_a_crash_between_void_and_requeue(tmp_path):
    store, t = make(tmp_path, ["a", "b", "c", "d"], swiss_rounds=2)
    t.advance()
    play_all(store, t, team_wins({"a"}))                 # a beats c twice; b-d draw twice
    store.void_game("S1-B1-G1", "rerun")                 # the runner died right here
    assert status_of(store, "S1-B1-G1") is GameStatus.VOID
    t2 = Tournament(Store(tmp_path / "db"), make_cfg(2))
    t2.rerun("S1-B1-G1")
    assert status_of(store, "S1-B1-G1") is GameStatus.QUEUED
    finish(store, t2, queued(store)[0], DRAW)            # a drew G1 and still won G2
    assert [(r.team_id, r.score) for r in t2.standings()] == [
        ("a", 1.5), ("b", 1.0), ("d", 1.0), ("c", 0.5)]


def test_rerun_of_a_void_game_of_a_disqualified_team_is_still_refused(tmp_path):
    store, t = make(tmp_path, ["a", "b", "c", "d"], swiss_rounds=2)
    t.advance()
    play_all(store, t, lambda s: DRAW)
    t.disqualify("a", "x", void=True)
    assert status_of(store, "S1-B1-G1") is GameStatus.VOID
    with pytest.raises(TournamentError, match="disqualified"):
        t.rerun("S1-B1-G1", force=True)


def test_unpairable_round_gives_an_actionable_error(tmp_path):
    store, t = make(tmp_path, ["a", "b"], swiss_rounds=2)
    t.advance()
    play_all(store, t, lambda s: DRAW)
    with pytest.raises(TournamentError) as e:
        t.advance()                                      # a and b already met
    msg = str(e.value)
    assert "Swiss round 2" in msg and "2 active teams" in msg
    assert "swiss_rounds" in msg and "arena.toml" in msg
