"""Swiss pairing and bye selection (pure functions)."""
from __future__ import annotations

from arena.models import Bye, Pairing


class PairingError(Exception):
    """No valid pairing exists for the given inputs."""


def _match(pool, scores, played):
    """Min-cost rematch-free perfect matching of `pool` (ranking order), or None.

    Ties are broken by DFS order: highest-ranked unpaired team first, Dutch
    partner first, then ascending score difference, then ranking order.
    """
    idx = {t: i for i, t in enumerate(pool)}
    groups: dict[float, list[str]] = {}
    for t in pool:
        groups.setdefault(scores[t], []).append(t)
    preferred = {}
    for g in groups.values():
        for i, t in enumerate(g):
            j = i + len(g) // 2
            if j != i and j < len(g):
                preferred[t] = g[j]

    best_cost = float("inf")
    best: list | None = None

    def dfs(unpaired, cost, current):
        nonlocal best_cost, best
        if not unpaired:
            if cost < best_cost:
                best_cost, best = cost, list(current)
            return
        t, rest = unpaired[0], unpaired[1:]
        pref = preferred.get(t)
        order = []
        if pref is not None and pref in rest:
            order.append(pref)
        others = [o for o in rest if o != pref]
        others.sort(key=lambda o: (abs(scores[t] - scores[o]), idx[o]))
        order.extend(others)
        for o in order:
            if frozenset((t, o)) in played:
                continue
            c = cost + (scores[t] - scores[o]) ** 2
            if c >= best_cost:
                continue
            current.append((t, o))
            dfs([x for x in rest if x != o], c, current)
            current.pop()

    dfs(list(pool), 0.0, [])
    return best


def pair_round(round_no, ranking, scores, played, had_bye, game1_whites, bye_points=1.0):
    bye = None
    if len(ranking) % 2:
        matching = None
        for cand in reversed(ranking):
            if cand in had_bye:
                continue
            rest = [t for t in ranking if t != cand]
            matching = _match(rest, scores, played)
            if matching is not None:
                bye = Bye(round_no, cand, bye_points)
                break
        if matching is None:
            raise PairingError(f"round {round_no}: no bye assignment leaves a valid pairing")
    else:
        matching = _match(list(ranking), scores, played)
        if matching is None:
            raise PairingError(f"round {round_no}: no rematch-free pairing exists")

    pairings = []
    for hi, lo in sorted(matching, key=lambda p: ranking.index(p[0])):
        # `hi` is always the higher-ranked member (DFS picks the first unpaired team)
        wh, wl = game1_whites.get(hi, 0), game1_whites.get(lo, 0)
        if wh < wl:
            white, black = hi, lo
        elif wl < wh:
            white, black = lo, hi
        elif round_no % 2:
            white, black = hi, lo
        else:
            white, black = lo, hi
        pairings.append(Pairing(round_no, white, black))
    return pairings, bye
