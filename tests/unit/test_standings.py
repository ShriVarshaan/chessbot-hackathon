"""Hand-derived fixtures for arena.standings. All expected values are literals."""
from arena.models import RoundEntry, Team
from arena.standings import compute_standings


def teams(*ids_orders):
    return [Team(team_id=i, name=i.upper(), draw_order=o) for i, o in ids_orders]


def match(rnd, a, b, pa, pb, wa=0, wb=0):
    return [
        RoundEntry(a, rnd, b, pa, True, wa),
        RoundEntry(b, rnd, a, pb, True, wb),
    ]


def bye(rnd, t, pts=1.0):
    return [RoundEntry(t, rnd, None, pts, False, 0)]


def unplayed(rnd, t, pts, opp=None):
    return [RoundEntry(t, rnd, opp, pts, False, 0)]


def ids(rows):
    return [r.team_id for r in rows]


def six_team_fixture():
    ts = teams(("a", 0), ("b", 1), ("c", 2), ("d", 3), ("e", 4), ("f", 5))
    es = (
        match(1, "a", "b", 2, 0) + match(1, "c", "d", 1.5, 0.5) + match(1, "e", "f", 1, 1)
        + match(2, "a", "d", 1.5, 0.5) + match(2, "b", "e", 0.5, 1.5) + match(2, "c", "f", 1.5, 0.5)
    )
    return ts, es


def test_1_distinct_scores_order_by_score_only():
    # Finals: A 2+1.5=3.5, C 1.5+1.5=3.0, E 1+1.5=2.5, F 1+0.5=1.5, D 0.5+0.5=1.0, B 0+0.5=0.5
    ts, es = six_team_fixture()
    rows = compute_standings(ts, es)
    assert [(r.team_id, r.score) for r in rows] == [
        ("a", 3.5), ("c", 3.0), ("e", 2.5), ("f", 1.5), ("d", 1.0), ("b", 0.5)]
    # Buchholz A = score(B)+score(D) = 0.5 + 1.0 = 1.5
    # SB A = 2*score(B) + 1.5*score(D) = 2*0.5 + 1.5*1.0 = 2.5
    by = {r.team_id: r for r in rows}
    assert by["a"].buchholz == 1.5
    assert by["a"].sonneborn_berger == 2.5
    # Buchholz: B = A+E = 3.5+2.5 = 6.0; C = D+F = 1.0+1.5 = 2.5; D = C+A = 6.5
    assert by["b"].buchholz == 6.0
    assert by["c"].buchholz == 2.5
    assert by["d"].buchholz == 6.5
    # SB C = 1.5*D + 1.5*F = 1.5*1.0 + 1.5*1.5 = 3.75
    assert by["c"].sonneborn_berger == 3.75
    assert all(r.head_to_head is None for r in rows)


def test_2_buchholz_breaks_score_tie():
    # R1: A-B 2-0, C-D 1-1. R2: A-D 1-1, B-C 1-1.
    # Finals A 3, B 1, C 2, D 2. Buchholz C = D+B = 2+1 = 3; D = C+A = 2+3 = 5.
    ts = teams(("a", 0), ("b", 1), ("c", 2), ("d", 3))  # c has the better lot
    es = match(1, "a", "b", 2, 0) + match(1, "c", "d", 1, 1) + match(2, "a", "d", 1, 1) + match(2, "b", "c", 1, 1)
    rows = compute_standings(ts, es)
    assert ids(rows) == ["a", "d", "c", "b"]
    assert [r.buchholz for r in rows] == [3.0, 5.0, 3.0, 5.0]  # A = B+D = 1+2; B = A+C = 3+2
    by = {r.team_id: r for r in rows}
    assert (by["c"].buchholz, by["d"].buchholz) == (3.0, 5.0)


def test_3_head_to_head_decides_between_two_who_played():
    # R1 A-B 1.5-0.5. R2 voided for both: A credited 0.5, B credited 1.5 (unplayed).
    # Finals A = B = 2.0. Buchholz A = B(2.0) + own(2.0) = 4.0; B = A(2.0) + own(2.0) = 4.0.
    # h2h A = 1.5, B = 0.5. Lot favours B, so only h2h puts A first.
    ts = teams(("a", 5), ("b", 1))
    es = match(1, "a", "b", 1.5, 0.5) + unplayed(2, "a", 0.5) + unplayed(2, "b", 1.5)
    rows = compute_standings(ts, es)
    assert ids(rows) == ["a", "b"]
    assert [r.head_to_head for r in rows] == [1.5, 0.5]
    assert [r.buchholz for r in rows] == [4.0, 4.0]


def test_4_three_way_tie_without_all_pairs_played_uses_sb():
    # R1 A-B 1-1, C bye. R2 B-C 1-1, A bye. Finals all 2.0.
    # Buchholz A = B(2)+own(2) = 4; B = A+C = 4; C = own+B = 4. A-C never met -> h2h None.
    # SB A = 1*B = 2; B = 1*A + 1*C = 4; C = 1*B = 2. B first despite worst lot; A beats C on lot.
    ts = teams(("a", 1), ("b", 3), ("c", 2))
    es = match(1, "a", "b", 1, 1) + bye(1, "c") + match(2, "b", "c", 1, 1) + bye(2, "a")
    rows = compute_standings(ts, es)
    assert ids(rows) == ["b", "a", "c"]
    assert [r.head_to_head for r in rows] == [None, None, None]
    assert [r.sonneborn_berger for r in rows] == [4.0, 2.0, 2.0]


def test_5_subgroup_reapplication_decides():
    # A-B: A 2, B 0. A-C: A 1, C 1. B-C: B 1.5, C 0.5. One unplayed round each:
    # A 0.5, B 2, C 2 -> finals A = 3.5, B = 3.5, C = 3.5.
    # Buchholz each = 3.5 + 3.5 + 3.5 = 10.5. h2h in the trio: A 3, B 1.5, C 1.5.
    # B and C tied -> sub-group {B,C}: B 1.5, C 0.5. Order A, B, C.
    # SB: B = 0*3.5 + 1.5*3.5 = 5.25 and C = 1*3.5 + 0.5*3.5 = 5.25 (tied), lot favours C.
    ts = teams(("a", 9), ("b", 3), ("c", 2))
    es = (match(1, "a", "b", 2, 0) + unplayed(1, "c", 2) + match(2, "a", "c", 1, 1) + unplayed(2, "b", 2)
          + match(3, "b", "c", 1.5, 0.5) + unplayed(3, "a", 0.5))
    rows = compute_standings(ts, es)
    assert ids(rows) == ["a", "b", "c"]
    assert [r.buchholz for r in rows] == [10.5, 10.5, 10.5]
    assert [r.head_to_head for r in rows] == [3.0, 1.5, 0.5]


def test_6_bye_uses_own_score_in_buchholz_and_zero_sb():
    # R1 A-B 1.5-0.5, C bye 1. R2 B-C 1-1, A bye 1. Finals A 2.5, B 1.5, C 2.0.
    # Buchholz A = B(1.5) + own(2.5) = 4.0; B = A+C = 2.5+2.0 = 4.5; C = own(2.0) + B(1.5) = 3.5.
    # SB A = 1.5*1.5 + 0 = 2.25; B = 0.5*2.5 + 1*2.0 = 3.25; C = 0 + 1*1.5 = 1.5.
    ts = teams(("a", 0), ("b", 1), ("c", 2))
    es = match(1, "a", "b", 1.5, 0.5) + bye(1, "c") + match(2, "b", "c", 1, 1) + bye(2, "a")
    rows = compute_standings(ts, es)
    assert [(r.team_id, r.score, r.buchholz, r.sonneborn_berger) for r in rows] == [
        ("a", 2.5, 4.0, 2.25), ("c", 2.0, 3.5, 1.5), ("b", 1.5, 4.5, 3.25)]


def test_7_forfeit_treated_like_bye():
    # A wins by forfeit over B (played=False, 2 points). Finals A 2, B 0.
    # Buchholz A = own 2 (not B's 0) = 2; B = own 0 (not A's 2) = 0. SB 0 for both.
    ts = teams(("a", 0), ("b", 1))
    es = unplayed(1, "a", 2, opp="b") + unplayed(1, "b", 0, opp="a")
    rows = compute_standings(ts, es)
    assert [(r.team_id, r.score, r.buchholz, r.sonneborn_berger) for r in rows] == [
        ("a", 2.0, 2.0, 0.0), ("b", 0.0, 0.0, 0.0)]
    assert [r.head_to_head for r in rows] == [None, None]


def test_8_everything_tied_draw_order_decides_and_zeros_for_no_entries():
    ts = teams(("x", 2), ("y", 0), ("z", 1))
    rows = compute_standings(ts, [])
    assert ids(rows) == ["y", "z", "x"]
    assert all((r.score, r.buchholz, r.sonneborn_berger, r.wins) == (0.0, 0.0, 0.0, 0) for r in rows)
    assert [r.draw_order for r in rows] == [0, 1, 2]


def test_wins_break_tie_before_draw_order():
    # Same two-round draw pattern; A has 1 win, B none, lot favours B.
    ts = teams(("a", 5), ("b", 1))
    es = match(1, "a", "b", 1, 1, wa=1, wb=0) + match(2, "a", "b", 1, 1, wa=0, wb=0)
    rows = compute_standings(ts, es)
    # h2h 2 vs 2 tied, SB 2*2 = 4 each tied, wins A 1 B 0
    assert ids(rows) == ["a", "b"]
    assert [r.wins for r in rows] == [1, 0]


def test_9_ranks_contiguous_and_deterministic():
    ts, es = six_team_fixture()
    first = compute_standings(ts, es)
    second = compute_standings(list(reversed(ts)), list(reversed(es)))
    assert [r.rank for r in first] == [1, 2, 3, 4, 5, 6]
    assert first == second
