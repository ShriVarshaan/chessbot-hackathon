"""Swiss standings and tiebreaks: pure functions of teams and round entries."""
from __future__ import annotations

from collections import defaultdict
from typing import Optional

from arena.models import RoundEntry, StandingRow, Team


def compute_standings(teams: list[Team], entries: list[RoundEntry]) -> list[StandingRow]:
    by_team: dict[str, list[RoundEntry]] = defaultdict(list)
    for e in entries:
        by_team[e.team_id].append(e)

    score = {tid: sum(e.points for e in es) for tid, es in by_team.items()}

    def final(tid: str) -> float:
        return score.get(tid, 0.0)

    buchholz: dict[str, float] = {}
    sb: dict[str, float] = {}
    wins: dict[str, int] = {}
    played_pairs: set[tuple[str, str]] = set()
    for t in teams:
        tid = t.team_id
        b = s = 0.0
        w = 0
        for e in by_team.get(tid, []):
            w += e.wins
            if e.played and e.opponent is not None:
                b += final(e.opponent)
                s += e.points * final(e.opponent)
                played_pairs.add((tid, e.opponent))
                played_pairs.add((e.opponent, tid))
            else:
                b += final(tid)
        buchholz[tid], sb[tid], wins[tid] = b, s, w

    h2h: dict[str, Optional[float]] = {t.team_id: None for t in teams}

    def split(group: list[str]) -> list[list[str]]:
        """Order a tie group by head-to-head; return clusters still tied, best first."""
        if len(group) < 2:
            return [group]
        members = set(group)
        if not all((a, b) in played_pairs for a in group for b in group if a != b):
            return [group]
        vals = {
            tid: sum(e.points for e in by_team.get(tid, [])
                     if e.played and e.opponent in members and e.opponent != tid)
            for tid in group
        }
        if len(set(vals.values())) == 1 and len(group) > 1:
            for tid in group:
                h2h[tid] = vals[tid]
            return [group]
        for tid in group:
            h2h[tid] = vals[tid]
        clusters: list[list[str]] = []
        for v in sorted(set(vals.values()), reverse=True):
            sub = [tid for tid in group if vals[tid] == v]
            clusters.extend(split(sub) if len(sub) < len(group) else [sub])
        return clusters

    draw = {t.team_id: t.draw_order for t in teams}
    ids = sorted(draw, key=lambda i: (-final(i), -buchholz[i], draw[i]))
    ordered: list[str] = []
    i = 0
    while i < len(ids):
        j = i
        key = (final(ids[i]), buchholz[ids[i]])
        while j < len(ids) and (final(ids[j]), buchholz[ids[j]]) == key:
            j += 1
        for cluster in split(ids[i:j]):
            ordered.extend(sorted(cluster, key=lambda x: (-sb[x], -wins[x], draw[x])))
        i = j

    return [
        StandingRow(rank=n, team_id=tid, score=final(tid), buchholz=buchholz[tid],
                    head_to_head=h2h[tid], sonneborn_berger=sb[tid], wins=wins[tid],
                    draw_order=draw[tid])
        for n, tid in enumerate(ordered, start=1)
    ]
