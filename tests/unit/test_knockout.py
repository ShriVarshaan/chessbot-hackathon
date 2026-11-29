import dataclasses

import pytest

from arena.knockout import (advance, armageddon_game, bracket_json, build_bracket,
                            match_games, match_status, record)
from arena.models import GameResult, Stage, TimeControl, Termination

S = [f"t{i}" for i in range(1, 9)]


def by_id(b):
    return {m.match_id: m for m in b}


def res(spec, result):
    return GameResult(spec.game_id, spec.white, spec.black, result,
                      Termination.CHECKMATE, 40, 10.0, 10.0)


def win_for(spec, team):
    return res(spec, "1-0" if spec.white == team else "0-1")


def test_eight_seed_pairings():
    b = build_bracket(S)
    assert [m.match_id for m in b] == ["QF1", "QF2", "QF3", "QF4", "SF1", "SF2", "F"]
    d = by_id(b)
    assert (d["QF1"].high_seed, d["QF1"].low_seed) == ("t1", "t8")
    assert (d["QF2"].high_seed, d["QF2"].low_seed) == ("t4", "t5")
    assert (d["QF3"].high_seed, d["QF3"].low_seed) == ("t2", "t7")
    assert (d["QF4"].high_seed, d["QF4"].low_seed) == ("t3", "t6")
    for k in ("SF1", "SF2", "F"):
        assert (d[k].high_seed, d[k].low_seed) == (None, None)
    assert d["QF1"].stage == Stage.QF and d["SF1"].stage == Stage.SF
    assert d["F"].stage == Stage.FINAL


def test_six_seeds_byes_for_one_and_two():
    d = by_id(build_bracket(S[:6]))
    assert d["QF1"].winner == "t1" and d["QF3"].winner == "t2"
    assert match_games(d["QF1"]) == [] and match_status(d["QF1"]) == "decided"
    assert d["QF2"].winner is None and d["QF4"].winner is None
    assert (d["QF1"].high_seed, d["QF1"].low_seed) == ("t1", None)


def test_five_seeds_three_byes():
    d = by_id(build_bracket(S[:5]))
    assert [d[k].winner for k in ("QF1", "QF2", "QF3", "QF4")] == ["t1", None, "t2", "t3"]


def test_four_seeds_semis_only():
    b = build_bracket(S[:4])
    assert [m.match_id for m in b] == ["SF1", "SF2", "F"]
    assert (b[0].high_seed, b[0].low_seed) == ("t1", "t4")
    assert (b[1].high_seed, b[1].low_seed) == ("t2", "t3")


def test_two_seeds_final_only():
    b = build_bracket(S[:2])
    assert [m.match_id for m in b] == ["F"]
    assert (b[0].high_seed, b[0].low_seed) == ("t1", "t2")


def test_fewer_than_two_seeds_raises():
    with pytest.raises(ValueError):
        build_bracket(["a"])


def test_qf_games():
    qf = by_id(build_bracket(S))["QF1"]
    g = match_games(qf)
    assert [x.game_id for x in g] == ["QF1-G1", "QF1-G2"]
    assert [(x.white, x.black) for x in g] == [("t1", "t8"), ("t8", "t1")]
    assert [x.opening_index for x in g] == [5, 5]
    for x in g:
        assert x.stage == Stage.QF and x.round == 1 and x.match_id == "QF1"
        assert x.tc_white == TimeControl(30.0, 0.5) and x.tc_black == TimeControl(30.0, 0.5)
        assert x.ply_cap == 150 and x.armageddon is False


def test_sf_and_final_games():
    d = by_id(build_bracket(S))
    sf = d["SF1"]
    sf.high_seed, sf.low_seed = "t1", "t4"
    g = match_games(sf)
    assert [x.game_id for x in g] == ["SF1-G1", "SF1-G2"]
    assert [x.opening_index for x in g] == [6, 6]
    assert [x.white for x in g] == ["t1", "t4"]
    assert all(x.stage == Stage.SF and x.round == 2 for x in g)
    f = d["F"]
    f.high_seed, f.low_seed = "t1", "t2"
    g = match_games(f)
    assert [x.game_id for x in g] == ["F-G1", "F-G2", "F-G3", "F-G4"]
    assert [x.opening_index for x in g] == [7, 7, 8, 8]
    assert [x.white for x in g] == ["t1", "t2", "t1", "t2"]
    assert all(x.stage == Stage.FINAL and x.round == 3 for x in g)


def test_unfilled_match_has_no_games_and_is_pending():
    sf = by_id(build_bracket(S))["SF1"]
    assert match_games(sf) == [] and match_status(sf) == "pending"


def test_qf_decided_by_points():
    qf = by_id(build_bracket(S))["QF1"]
    g = match_games(qf)
    record(qf, res(g[0], "1-0"))
    assert match_status(qf) == "pending" and qf.winner is None
    record(qf, res(g[1], "1/2-1/2"))
    assert match_status(qf) == "decided" and qf.winner == "t1"


def test_level_needs_armageddon_with_exact_spec():
    qf = by_id(build_bracket(S))["QF1"]
    g = match_games(qf)
    record(qf, res(g[0], "1-0"))   # t1 wins
    record(qf, res(g[1], "1-0"))   # t8 (white) wins
    assert match_status(qf) == "needs_armageddon" and qf.winner is None
    a = armageddon_game(qf)
    assert a.game_id == "QF1-ARM" and a.match_id == "QF1" and a.stage == Stage.QF
    assert a.white == "t8" and a.black == "t1"
    assert a.opening_index == 9 and a.armageddon is True
    assert a.tc_white == TimeControl(30.0, 0.5) and a.tc_black == TimeControl(20.0, 0.5)
    assert a.ply_cap == 150 and a.round == 1


def level_qf():
    qf = by_id(build_bracket(S))["QF1"]
    for s in match_games(qf):
        record(qf, res(s, "1-0"))
    return qf


def test_armageddon_draw_high_seed_advances():
    qf = level_qf()
    record(qf, res(armageddon_game(qf), "1/2-1/2"))
    assert match_status(qf) == "decided" and qf.winner == "t1"


def test_armageddon_white_win_low_seed_advances():
    qf = level_qf()
    record(qf, res(armageddon_game(qf), "1-0"))
    assert qf.winner == "t8"


def test_armageddon_black_win_high_seed_advances():
    qf = level_qf()
    record(qf, res(armageddon_game(qf), "0-1"))
    assert qf.winner == "t1"


def test_final_two_two_goes_to_armageddon():
    f = build_bracket(S[:2])[0]
    for s in match_games(f):
        record(f, win_for(s, "t1" if s.game_id in ("F-G1", "F-G3") else "t2"))
    assert match_status(f) == "needs_armageddon"
    assert armageddon_game(f).game_id == "F-ARM"
    assert armageddon_game(f).white == "t2"


def test_record_unknown_game_raises():
    qf = by_id(build_bracket(S))["QF1"]
    bad = GameResult("QF2-G1", "t4", "t5", "1-0", Termination.CHECKMATE, 1, 1.0, 1.0)
    with pytest.raises(ValueError):
        record(qf, bad)


def test_armageddon_game_requires_level_match():
    qf = by_id(build_bracket(S))["QF1"]
    with pytest.raises(ValueError):
        armageddon_game(qf)


def play(b, pick):
    """Play every ready, undecided match; pick(match) is the winning team."""
    for m in b:
        if m.winner or m.high_seed is None or m.low_seed is None:
            continue
        for s in match_games(m):
            record(m, win_for(s, pick(m)))


def test_full_eight_team_run():
    b = build_bracket(S)
    d = by_id(b)
    assert advance(b) == []
    play(b, lambda m: m.high_seed)
    new = advance(b)
    assert [m.match_id for m in new] == ["SF1", "SF2"]
    assert (d["SF1"].high_seed, d["SF1"].low_seed) == ("t1", "t4")
    assert (d["SF2"].high_seed, d["SF2"].low_seed) == ("t2", "t3")
    assert advance(b) == []
    play(b, lambda m: m.low_seed)
    new = advance(b)
    assert [m.match_id for m in new] == ["F"]
    assert (d["F"].high_seed, d["F"].low_seed) == ("t3", "t4")
    play(b, lambda m: m.low_seed)
    assert d["F"].winner == "t4"


def test_advance_after_byes_fills_semis_with_seed_order():
    b = build_bracket(S[:5])
    d = by_id(b)
    for s in match_games(d["QF2"]):
        record(d["QF2"], win_for(s, "t5"))
    new = advance(b)
    assert [m.match_id for m in new] == ["SF1", "SF2"]
    assert (d["SF1"].high_seed, d["SF1"].low_seed) == ("t1", "t5")
    assert (d["SF2"].high_seed, d["SF2"].low_seed) == ("t2", "t3")


def test_bracket_json_literal():
    b = build_bracket(S)
    d = by_id(b)
    g = match_games(d["QF1"])
    record(d["QF1"], res(g[0], "1-0"))
    record(d["QF1"], res(g[1], "0-1"))
    out = bracket_json(b)
    assert out["matches"][0] == {"match_id": "QF1", "stage": "qf", "high_seed": "t1",
                                 "low_seed": "t8", "score": [2.0, 0.0], "winner": "t1"}
    assert out["matches"][1] == {"match_id": "QF2", "stage": "qf", "high_seed": "t4",
                                 "low_seed": "t5", "score": [0.0, 0.0], "winner": None}
    assert out["matches"][4] == {"match_id": "SF1", "stage": "sf", "high_seed": None,
                                 "low_seed": None, "score": [0.0, 0.0], "winner": None}
    assert len(out["matches"]) == 7 and list(out) == ["matches"]


def clone(bracket):
    """Rebuild fresh MatchState objects from plain fields (as a persistence layer would)."""
    return [type(m)(**{f.name: getattr(m, f.name) for f in dataclasses.fields(m)})
            for m in bracket]


def test_advance_is_stateless_after_upsets():
    b = build_bracket(S)
    d = by_id(b)
    for s in match_games(d["QF1"]):
        record(d["QF1"], win_for(s, "t8"))
    for s in match_games(d["QF2"]):
        record(d["QF2"], win_for(s, "t4"))
    for s in match_games(d["QF3"]):
        record(d["QF3"], win_for(s, "t2"))
    for s in match_games(d["QF4"]):
        record(d["QF4"], win_for(s, "t6"))
    b2 = clone(b)
    assert not hasattr(b2[0], "_rank")
    d2 = by_id(b2)
    assert [m.match_id for m in advance(b2)] == ["SF1", "SF2"]
    assert (d2["SF1"].high_seed, d2["SF1"].low_seed) == ("t4", "t8")
    assert (d2["SF2"].high_seed, d2["SF2"].low_seed) == ("t2", "t6")
    assert match_games(d2["SF1"])[0].white == "t4"
    for s in match_games(d2["SF1"]):
        record(d2["SF1"], win_for(s, "t8"))
    for s in match_games(d2["SF2"]):
        record(d2["SF2"], win_for(s, "t2"))
    b3 = clone(b2)
    d3 = by_id(b3)
    assert [m.match_id for m in advance(b3)] == ["F"]
    assert (d3["F"].high_seed, d3["F"].low_seed) == ("t2", "t8")
    assert match_games(d3["F"])[0].white == "t2"


def test_three_seeds_four_bracket_with_bye():
    b = build_bracket(S[:3])
    d = by_id(b)
    assert [m.match_id for m in b] == ["SF1", "SF2", "F"]
    assert (d["SF1"].high_seed, d["SF1"].low_seed, d["SF1"].winner) == ("t1", None, "t1")
    assert (d["SF2"].high_seed, d["SF2"].low_seed) == ("t2", "t3")
    for s in match_games(d["SF2"]):
        record(d["SF2"], win_for(s, "t3"))
    assert [m.match_id for m in advance(clone(b))] == ["F"]
    advance(b)
    assert (d["F"].high_seed, d["F"].low_seed) == ("t1", "t3")


def test_more_than_eight_seeds_uses_top_eight():
    b = build_bracket([f"t{i}" for i in range(1, 12)])
    d = by_id(b)
    assert len(b) == 7
    assert (d["QF1"].high_seed, d["QF1"].low_seed) == ("t1", "t8")


def test_size_caps_bracket():
    b = build_bracket(S, size=4)
    assert [m.match_id for m in b] == ["SF1", "SF2", "F"]
    assert (b[1].high_seed, b[1].low_seed) == ("t2", "t3")


def test_record_replaces_duplicate_game_and_updates_winner():
    qf = by_id(build_bracket(S))["QF1"]
    g = match_games(qf)
    record(qf, res(g[0], "1-0"))
    record(qf, res(g[1], "0-1"))
    assert qf.winner == "t1"
    record(qf, res(g[1], "1-0"))  # correction: t8 wins G2 -> level
    assert len(qf.games) == 2
    assert qf.winner is None and match_status(qf) == "needs_armageddon"
    record(qf, res(g[1], "0-1"))
    assert qf.winner == "t1"


def test_correction_after_armageddon_clears_or_keeps_consistent():
    qf = level_qf()
    record(qf, res(armageddon_game(qf), "1-0"))
    assert qf.winner == "t8"
    with pytest.raises(ValueError):
        record(qf, res(match_games(qf)[0], "0-1"))
    assert qf.winner == "t8"


def test_record_on_match_without_teams_raises():
    sf = by_id(build_bracket(S))["SF1"]
    with pytest.raises(ValueError):
        record(sf, GameResult("SF1-G1", "a", "b", "1-0", Termination.CHECKMATE, 1, 1.0, 1.0))


def test_record_rejects_bad_result_string():
    qf = by_id(build_bracket(S))["QF1"]
    bad = GameResult("QF1-G1", "t1", "t8", "2-0", Termination.CHECKMATE, 1, 1.0, 1.0)
    with pytest.raises(ValueError):
        record(qf, bad)
    assert qf.games == []


def test_final_games_sorted_numerically():
    f = build_bracket(S[:2])[0]
    specs = match_games(f)
    for s in reversed(specs):
        record(f, res(s, "1/2-1/2"))
    assert [g.game_id for g in f.games] == ["F-G1", "F-G2", "F-G3", "F-G4"]
