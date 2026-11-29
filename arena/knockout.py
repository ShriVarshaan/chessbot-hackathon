"""Knockout bracket and Armageddon: pure functions over `MatchState`."""
from __future__ import annotations

from arena.models import GameResult, GameSpec, MatchState, Stage, TimeControl

_ROUND = {Stage.QF: 1, Stage.SF: 2, Stage.FINAL: 3}
_REGULAR_TC = TimeControl(30.0, 0.5)
_ARM_BLACK_TC = TimeControl(20.0, 0.5)
# (opening index per regular game) by stage
_OPENINGS = {Stage.QF: [5, 5], Stage.SF: [6, 6], Stage.FINAL: [7, 7, 8, 8]}
_ARM_OPENING = 9

# 1-based seed pairings of the first round, by bracket size
_FIRST_ROUND = {
    8: [("QF1", Stage.QF, 1, 8), ("QF2", Stage.QF, 4, 5),
        ("QF3", Stage.QF, 2, 7), ("QF4", Stage.QF, 3, 6)],
    4: [("SF1", Stage.SF, 1, 4), ("SF2", Stage.SF, 2, 3)],
    2: [],
}
_FEEDERS = {"SF1": ("QF1", "QF2"), "SF2": ("QF3", "QF4"), "F": ("SF1", "SF2")}


def build_bracket(seeds: list[str], size: int = 8) -> list[MatchState]:
    """Build the bracket. `size` is only an upper cap; the real size is the
    smallest of 2, 4, 8 that fits `len(seeds)` (capped at `size`, max 8).
    Seeds beyond the bracket size (top 8 at most) are ignored."""
    n = len(seeds)
    if n < 2:
        raise ValueError("need at least 2 seeds")
    real = 2
    while real < n and real < min(size, 8):
        real *= 2
    seeds = list(seeds[:real])

    def team(seed_no: int):
        return seeds[seed_no - 1] if seed_no <= len(seeds) else None

    bracket: list[MatchState] = []
    for mid, stage, a, b in _FIRST_ROUND[real]:
        high, low = team(a), team(b)
        m = MatchState(mid, stage, high, low)
        if low is None:  # bye (high is always present for the better seed)
            m.winner = high
        bracket.append(m)
    if real == 8:
        bracket.append(MatchState("SF1", Stage.SF, None, None))
        bracket.append(MatchState("SF2", Stage.SF, None, None))
    if real == 2:
        bracket.append(MatchState("F", Stage.FINAL, seeds[0], seeds[1]))
    else:
        bracket.append(MatchState("F", Stage.FINAL, None, None))
    return bracket


def _n_regular(match: MatchState) -> int:
    return len(_OPENINGS[match.stage])


def _spec(match: MatchState, suffix: str, white: str, black: str, opening: int,
          tc_white: TimeControl, tc_black: TimeControl, arm: bool) -> GameSpec:
    return GameSpec(
        game_id=f"{match.match_id}-{suffix}", stage=match.stage,
        round=_ROUND[match.stage], match_id=match.match_id, white=white, black=black,
        opening_index=opening, tc_white=tc_white, tc_black=tc_black, ply_cap=150,
        armageddon=arm)


def _playable(match: MatchState) -> bool:
    return match.high_seed is not None and match.low_seed is not None


def match_games(match: MatchState) -> list[GameSpec]:
    if not _playable(match):
        return []
    out = []
    for i, opening in enumerate(_OPENINGS[match.stage]):
        # games 1, 3: high seed White; games 2, 4: swapped
        hw = i % 2 == 0
        white, black = ((match.high_seed, match.low_seed) if hw
                        else (match.low_seed, match.high_seed))
        out.append(_spec(match, f"G{i + 1}", white, black, opening,
                         _REGULAR_TC, _REGULAR_TC, False))
    return out


def _points(match: MatchState) -> tuple[float, float]:
    hi = sum(g.points(match.high_seed) for g in match.games)
    lo = sum(g.points(match.low_seed) for g in match.games)
    return hi, lo


def _outcome(match: MatchState) -> tuple[str, str | None]:
    """Stateless (status, winner) derived from the teams and recorded games."""
    if not _playable(match):
        return ("decided", match.winner) if match.winner is not None else ("pending", None)
    if len(match.games) < _n_regular(match):
        return "pending", None
    hi, lo = _points(match)
    if hi > lo:
        return "decided", match.high_seed
    if lo > hi:
        return "decided", match.low_seed
    if match.armageddon is None:
        return "needs_armageddon", None
    # White wins -> White advances; draw or Black win -> Black advances
    a = match.armageddon
    return "decided", (a.white if a.result == "1-0" else a.black)


def match_status(match: MatchState) -> str:
    return _outcome(match)[0]


def armageddon_game(match: MatchState) -> GameSpec:
    if match_status(match) != "needs_armageddon":
        raise ValueError(f"{match.match_id} does not need an Armageddon")
    return _spec(match, "ARM", match.low_seed, match.high_seed, _ARM_OPENING,
                 _REGULAR_TC, _ARM_BLACK_TC, True)


def _games_level(match: MatchState) -> bool:
    if not _playable(match) or len(match.games) < _n_regular(match):
        return False
    hi, lo = _points(match)
    return hi == lo


def record(match: MatchState, result: GameResult) -> None:
    """Route a result into the match and recompute the winner from scratch.

    Re-recording an existing game_id replaces it (correction/rerun)."""
    gid = result.game_id
    if result.result not in ("1-0", "0-1", "1/2-1/2"):
        raise ValueError(f"bad result {result.result!r}")
    regular = {f"{match.match_id}-G{i + 1}" for i in range(_n_regular(match))}
    if gid == f"{match.match_id}-ARM":
        if not _games_level(match):
            raise ValueError(f"{match.match_id} does not need an Armageddon")
        match.armageddon = result
    elif gid in regular:
        if not _playable(match):
            raise ValueError(f"{match.match_id} has no teams yet")
        if match.armageddon is not None:
            raise ValueError(f"{match.match_id} Armageddon already recorded")
        games = [g for g in match.games if g.game_id != gid] + [result]
        match.games = sorted(games, key=lambda g: int(g.game_id.rsplit("-G", 1)[1]))
    else:
        raise ValueError(f"game {gid} does not belong to match {match.match_id}")
    match.winner = _outcome(match)[1]


def _seed_numbers(bracket: list[MatchState]) -> dict[str, int]:
    """Original seed number of every team, from the first-round matches."""
    ids = {m.match_id for m in bracket}
    size = 8 if "QF1" in ids else 4
    d = {m.match_id: m for m in bracket}
    rank: dict[str, int] = {}
    for mid, _stage, a, b in _FIRST_ROUND[size]:
        m = d.get(mid)
        if m is None:
            continue
        if m.high_seed is not None:
            rank[m.high_seed] = a
        if m.low_seed is not None:
            rank[m.low_seed] = b
    return rank


def advance(bracket: list[MatchState]) -> list[MatchState]:
    """Fill later matches whose feeders are decided; return the newly filled ones."""
    d = {m.match_id: m for m in bracket}
    rank = _seed_numbers(bracket)
    new = []
    for m in bracket:
        feeders = _FEEDERS.get(m.match_id)
        if feeders is None or m.high_seed is not None or m.low_seed is not None:
            continue
        if feeders[0] not in d:
            continue
        a, b = d[feeders[0]].winner, d[feeders[1]].winner
        if a is None or b is None:
            continue
        if rank.get(b, 0) < rank.get(a, 0):
            a, b = b, a
        m.high_seed, m.low_seed = a, b
        new.append(m)
    return new


def bracket_json(bracket: list[MatchState]) -> dict:
    matches = []
    for m in bracket:
        hi, lo = _points(m) if _playable(m) else (0.0, 0.0)
        matches.append({
            "match_id": m.match_id, "stage": m.stage.value,
            "high_seed": m.high_seed, "low_seed": m.low_seed,
            "score": [float(hi), float(lo)], "winner": m.winner,
        })
    return {"matches": matches}
