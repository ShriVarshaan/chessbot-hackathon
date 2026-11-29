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
    smallest of 2, 4, 8 that fits `len(seeds)` (capped at `size`, max 8)."""
    n = len(seeds)
    if n < 2:
        raise ValueError("need at least 2 seeds")
    real = 2
    while real < n and real < min(size, 8):
        real *= 2
    seeds = list(seeds[:real])
    rank = {t: i + 1 for i, t in enumerate(seeds)}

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
    for m in bracket:
        m._rank = rank  # seed numbers, used by advance to order high/low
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


def match_status(match: MatchState) -> str:
    if match.winner is not None:
        return "decided"
    if not _playable(match):
        return "pending"
    if match.armageddon is not None:
        return "decided"
    if len(match.games) < _n_regular(match):
        return "pending"
    hi, lo = _points(match)
    return "needs_armageddon" if hi == lo else "decided"


def armageddon_game(match: MatchState) -> GameSpec:
    if match_status(match) != "needs_armageddon":
        raise ValueError(f"{match.match_id} does not need an Armageddon")
    return _spec(match, "ARM", match.low_seed, match.high_seed, _ARM_OPENING,
                 _REGULAR_TC, _ARM_BLACK_TC, True)


def _resolve_winner(match: MatchState) -> None:
    if match.winner is not None or not _playable(match):
        return
    if match.armageddon is not None:
        # White wins -> White advances; draw or Black win -> Black advances
        a = match.armageddon
        match.winner = a.white if a.result == "1-0" else a.black
        return
    if len(match.games) < _n_regular(match):
        return
    hi, lo = _points(match)
    if hi > lo:
        match.winner = match.high_seed
    elif lo > hi:
        match.winner = match.low_seed


def record(match: MatchState, result: GameResult) -> None:
    gid = result.game_id
    regular = {f"{match.match_id}-G{i + 1}" for i in range(_n_regular(match))}
    if gid == f"{match.match_id}-ARM":
        if match_status(match) != "needs_armageddon":
            raise ValueError(f"{match.match_id} does not need an Armageddon")
        match.armageddon = result
    elif gid in regular:
        if not _playable(match):
            raise ValueError(f"{match.match_id} has no teams yet")
        match.games = [g for g in match.games if g.game_id != gid] + [result]
        match.games.sort(key=lambda g: g.game_id)
    else:
        raise ValueError(f"game {gid} does not belong to match {match.match_id}")
    _resolve_winner(match)


def advance(bracket: list[MatchState]) -> list[MatchState]:
    """Fill later matches whose feeders are decided; return the newly filled ones."""
    d = {m.match_id: m for m in bracket}
    rank = getattr(bracket[0], "_rank", {}) if bracket else {}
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
