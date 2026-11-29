import random
import time

import pytest

from arena.models import Bye, Pairing
from arena.swiss import PairingError, pair_round


def fs(a, b):
    return frozenset({a, b})


def zero(names):
    return {n: 0 for n in names}


def test_round1_six_teams_dutch_pairing():
    r = list("abcdef")
    pairings, bye = pair_round(1, r, zero(r), set(), set(), zero(r))
    assert bye is None
    assert pairings == [Pairing(1, "a", "d"), Pairing(1, "b", "e"), Pairing(1, "c", "f")]


def test_round2_rematch_dutch_partner_uses_next_best():
    r = list("abcdef")
    scores = {"a": 2, "b": 2, "c": 2, "d": 0, "e": 0, "f": 0}
    played = {fs("a", "d"), fs("b", "e"), fs("c", "f"), fs("a", "b")}
    pairings, bye = pair_round(2, r, scores, played, set(), zero(r))
    assert bye is None
    # even round, equal white counts: lower-ranked team is White in game 1
    assert pairings == [Pairing(2, "c", "a"), Pairing(2, "d", "b"), Pairing(2, "f", "e")]


def test_round2_dutch_partner_used_when_not_a_rematch():
    r = list("abcdef")
    scores = {"a": 2, "b": 2, "c": 2, "d": 0, "e": 0, "f": 0}
    played = {fs("a", "d"), fs("b", "e"), fs("c", "f")}
    pairings, _ = pair_round(2, r, scores, played, set(), zero(r))
    assert pairings == [Pairing(2, "b", "a"), Pairing(2, "d", "c"), Pairing(2, "f", "e")]


def test_bye_goes_to_bottom_team():
    r = list("abcde")
    pairings, bye = pair_round(1, r, zero(r), set(), set(), zero(r))
    assert bye == Bye(1, "e", 1.0)
    assert pairings == [Pairing(1, "a", "c"), Pairing(1, "b", "d")]


def test_bye_skips_team_that_already_had_one():
    r = list("abcde")
    pairings, bye = pair_round(1, r, zero(r), set(), {"e"}, zero(r))
    assert bye == Bye(1, "d", 1.0)
    assert pairings == [Pairing(1, "a", "c"), Pairing(1, "b", "e")]


def test_bye_skips_team_whose_bye_would_strand_the_rest():
    r = list("abcde")
    played = {fs("a", "b"), fs("a", "c"), fs("a", "d")}
    pairings, bye = pair_round(1, r, zero(r), played, set(), zero(r))
    # bye to e leaves a with no opponent; bye to d works
    assert bye == Bye(1, "d", 1.0)
    assert pairings == [Pairing(1, "a", "e"), Pairing(1, "b", "c")]


def test_bye_points_parameter():
    r = list("abc")
    _, bye = pair_round(1, r, zero(r), set(), set(), zero(r), bye_points=2.0)
    assert bye == Bye(1, "c", 2.0)


def test_no_eligible_bye_raises():
    r = list("abc")
    with pytest.raises(PairingError):
        pair_round(1, r, zero(r), set(), {"a", "b", "c"}, zero(r))


def test_no_matching_raises():
    r = list("abcd")
    played = {fs("a", "b"), fs("a", "c"), fs("a", "d")}
    with pytest.raises(PairingError):
        pair_round(2, r, zero(r), played, set(), zero(r))


def test_colour_fewer_game1_whites_gets_white():
    r = list("ab")
    g = {"a": 1, "b": 0}
    assert pair_round(1, r, zero(r), set(), set(), g)[0] == [Pairing(1, "b", "a")]
    g = {"a": 0, "b": 2}
    assert pair_round(2, r, zero(r), set(), set(), g)[0] == [Pairing(2, "a", "b")]


def test_colour_tie_odd_round_higher_ranked_white():
    r = list("ab")
    g = {"a": 1, "b": 1}
    assert pair_round(3, r, zero(r), set(), set(), g)[0] == [Pairing(3, "a", "b")]


def test_colour_tie_even_round_lower_ranked_white():
    r = list("ab")
    g = {"a": 1, "b": 1}
    assert pair_round(4, r, zero(r), set(), set(), g)[0] == [Pairing(4, "b", "a")]


def test_minimises_squared_score_difference():
    # a=3,b=2,c=2,d=1: a-b,c-d costs 1+1=2 ; a-c,b-d same 2; a-d,b-c costs 4+0.
    r = list("abcd")
    scores = {"a": 3, "b": 2, "c": 2, "d": 1}
    pairings, _ = pair_round(1, r, scores, set(), set(), zero(r))
    assert pairings == [Pairing(1, "a", "b"), Pairing(1, "c", "d")]


def test_board_order_by_higher_ranked_member():
    r = list("abcd")
    scores = {"a": 2, "b": 0, "c": 2, "d": 0}
    played = {fs("a", "c")}
    pairings, _ = pair_round(1, r, scores, played, set(), zero(r))
    # a-b / c-d cost 8 ; a-d / b-c cost 8 ; first found: a tries b before d
    assert pairings == [Pairing(1, "a", "b"), Pairing(1, "c", "d")]


# ---- property test -------------------------------------------------------

def _can_pair(teams, played):
    if not teams:
        return True
    t, rest = teams[0], teams[1:]
    for i, o in enumerate(rest):
        if fs(t, o) not in played and _can_pair(rest[:i] + rest[i + 1:], played):
            return True
    return False


def _simulate(rng, n):
    teams = [f"t{i:02d}" for i in range(n)]
    scores = {t: 0.0 for t in teams}
    played, had_bye = set(), set()
    whites = {t: 0 for t in teams}
    for rnd in range(1, 5):
        ranking = sorted(teams, key=lambda t: (-scores[t], teams.index(t)))
        args = (rnd, ranking, dict(scores), set(played), set(had_bye), dict(whites))
        pairings, bye = pair_round(*args)
        again = pair_round(*args)
        assert (pairings, bye) == again
        seen = []
        if n % 2:
            assert bye is not None
            expected = None
            for cand in reversed(ranking):
                if cand in had_bye:
                    continue
                if _can_pair([t for t in ranking if t != cand], played):
                    expected = cand
                    break
            assert bye.team_id == expected
            assert bye.team_id not in had_bye
            had_bye.add(bye.team_id)
            scores[bye.team_id] += bye.points
            seen.append(bye.team_id)
        else:
            assert bye is None
        for p in pairings:
            assert p.round == rnd
            pair = fs(p.first_white, p.first_black)
            assert len(pair) == 2 and pair not in played
            played.add(pair)
            whites[p.first_white] += 1
            x = rng.choice([0, 0.5, 1]) + rng.choice([0, 0.5, 1])
            scores[p.first_white] += x
            scores[p.first_black] += 2 - x
            seen += [p.first_white, p.first_black]
        assert sorted(seen) == sorted(teams)


def test_property_four_rounds_random_results():
    rng = random.Random(20240601)
    for run in range(2000):
        _simulate(rng, 8 + run % 9)


def test_performance_n16_round4_spread_scores():
    r = [f"t{i:02d}" for i in range(16)]
    scores = {t: 5.5 - 0.5 * i for i, t in enumerate(r)}
    played = {fs(r[i], r[i ^ k]) for i in range(16) for k in (1, 2, 3)}
    start = time.perf_counter()
    pairings, bye = pair_round(4, r, scores, played, set(), zero(r))
    assert time.perf_counter() - start < 1.0
    assert bye is None and len(pairings) == 8
