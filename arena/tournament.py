"""Tournament state machine: Swiss rounds, then a knockout, with DQ / void / rerun / forfeit.

All state lives in the store. A `Tournament` keeps nothing between calls except its parsed
config, so two objects built on the same store give identical answers (that is resume).

How the pieces fit:
  * Swiss rounds are paired once, saved with `store.save_round(Stage.SWISS, r, payload)` and
    never re-paired. Round entries (and so standings) are derived from the stored pairings
    plus the recorded results every time they are asked for.
  * The knockout is stateless too: only the seed list is stored (`Stage.QF`, round 0). The
    bracket is rebuilt from those seeds plus the recorded results on every call.
  * `advance()` is idempotent and also self-healing: it re-adds games of a stored round whose
    games were never added, and it finishes forfeits a crash left half done.
  * `disqualify` and `rerun` only write what they are told to; the caller (the scheduler or
    the admin CLI) calls `advance()` afterwards to create whatever work became available.
"""
from __future__ import annotations

import dataclasses
import random
import re
import threading
from collections import defaultdict

from arena import knockout, swiss
from arena.models import (
    GameResult, GameSpec, GameStatus, MatchState, RoundEntry, Stage, StandingRow, Team,
    TimeControl, Termination,
)
from arena.standings import compute_standings
from arena.store import Store, StoreError


class TournamentError(Exception):
    """A request the tournament cannot honour (bad input, or refused by the rules)."""


_TEAM_ID = re.compile(r"^[a-z0-9-]{1,32}$")
_KO_ROUND = {Stage.QF: 1, Stage.SF: 2, Stage.FINAL: 3}
_KO_STAGES = (Stage.QF, Stage.SF, Stage.FINAL)
_PHASES = ("setup", "swiss", "knockout", "done")


# ---------------------------------------------------------------- forfeit helpers

def forfeit_result(game_id: str, winner: str, white: str, black: str,
                   reason: str = "") -> GameResult:
    """The result of a game awarded by forfeit to `winner` (one of `white` / `black`).

    The scheduler (T10b) builds this for a running game it has aborted because a team was
    disqualified, records it with `store.record_result(result, forfeit_pgn(result), {...})`
    and then calls `Tournament.on_result(result)`."""
    if winner not in (white, black):
        raise ValueError(f"forfeit winner {winner!r} is neither {white!r} nor {black!r}")
    return GameResult(game_id=game_id, white=white, black=black,
                      result="1-0" if winner == white else "0-1",
                      termination=Termination.FORFEIT, plies=0,
                      white_time_left=0.0, black_time_left=0.0, detail=reason)


def forfeit_pgn(result: GameResult) -> str:
    """Minimal PGN for a forfeit: tags only, no moves."""
    return (f'[Event "{result.game_id}"]\n[White "{result.white}"]\n'
            f'[Black "{result.black}"]\n[Result "{result.result}"]\n'
            f'[Termination "forfeit"]\n\n{result.result}\n')


# ---------------------------------------------------------------- tournament

class Tournament:
    def __init__(self, store: Store, cfg: dict):
        self.store = store
        self.cfg = cfg
        t = cfg.get("tournament", {})
        tm = cfg.get("time", {})
        self._seed = t.get("seed", 0)
        self._swiss_rounds = int(t.get("swiss_rounds", 4))
        if self._swiss_rounds < 1:
            raise TournamentError("swiss_rounds must be at least 1")
        self._ko_size = int(t.get("knockout_size", 8))
        self._bye_points = float(t.get("bye_points", 1.0))
        inc = float(tm.get("increment", 0.5))
        self._tc = TimeControl(float(tm.get("base", 30.0)), inc)
        self._arm_white = TimeControl(float(tm.get("armageddon_white_base", 30.0)), inc)
        self._arm_black = TimeControl(float(tm.get("armageddon_black_base", 20.0)), inc)
        self._ply_cap = int(tm.get("ply_cap", 150))
        self._lock = threading.RLock()

    # ------------------------------------------------------------ registration
    def register(self, teams: list[tuple[str, str]]) -> list[Team]:
        with self._lock:
            ids = [tid for tid, _ in teams]
            if len(set(ids)) != len(ids):
                raise TournamentError("duplicate team_id in registration")
            for tid, name in teams:
                if not _TEAM_ID.match(tid):
                    raise TournamentError(f"bad team_id {tid!r}: use [a-z0-9-], 1-32 chars")
                if not name or not name.strip():
                    raise TournamentError(f"team {tid} has an empty name")
            existing = {t.team_id: t for t in self.store.teams()}
            new_ids = sorted(i for i in ids if i not in existing)
            if new_ids and self.phase() != "setup":
                raise TournamentError("cannot register new teams after the tournament started")
            order = list(new_ids)
            random.Random(self._seed).shuffle(order)
            base = max((t.draw_order for t in existing.values()), default=-1) + 1
            draw = {tid: base + k for k, tid in enumerate(order)}
            for tid, name in teams:
                keep = existing[tid].draw_order if tid in existing else draw[tid]
                self.store.add_team(Team(tid, name, keep, None))
            by_id = {t.team_id: t for t in self.store.teams()}
            return sorted((by_id[i] for i in ids), key=lambda t: t.draw_order)

    # ------------------------------------------------------------ small readers
    def _swiss_rounds_stored(self) -> dict[int, dict]:
        return {r: p for st, r, p in self.store.rounds() if st is Stage.SWISS}

    def _seeds(self) -> list[str] | None:
        payload = self.store.load_round(Stage.QF, 0)
        return list(payload["seeds"]) if payload else None

    def _dq(self) -> set[str]:
        return set(self.store.disqualified())

    # ------------------------------------------------------------ phase
    def phase(self) -> str:
        with self._lock:
            if self._seeds() is not None:
                return "done" if self.champion() is not None else "knockout"
            return "swiss" if self._swiss_rounds_stored() else "setup"

    def current(self) -> tuple[Stage, int]:
        with self._lock:
            if self._seeds() is None:
                return (Stage.SWISS, max(self._swiss_rounds_stored(), default=0))
            raise NotImplementedError

    # ------------------------------------------------------------ swiss: specs and entries
    def _swiss_specs(self, r: int, payload: dict) -> list[GameSpec]:
        opening = ((r - 1) % 10) + 1
        out = []
        for board, (w, b) in enumerate(payload["pairings"], start=1):
            mid = f"S{r}-B{board}"
            for suffix, white, black in (("G1", w, b), ("G2", b, w)):
                out.append(GameSpec(
                    game_id=f"{mid}-{suffix}", stage=Stage.SWISS, round=r, match_id=mid,
                    white=white, black=black, opening_index=opening,
                    tc_white=self._tc, tc_black=self._tc, ply_cap=self._ply_cap,
                    armageddon=False))
        return out

    def _swiss_view(self):
        rounds = self._swiss_rounds_stored()
        status = {s.game_id: st for s, st in self.store.games(stage=Stage.SWISS)}
        results = {r.game_id: r for r in self.store.results()}
        return rounds, status, results

    @staticmethod
    def _board_state(r, board, w, b, status, results, dq):
        """None while unresolved; ("voided",) or ("played", result_g1, result_g2)."""
        g1, g2 = f"S{r}-B{board}-G1", f"S{r}-B{board}-G2"
        sts = (status.get(g1), status.get(g2))
        if None in sts:
            return None
        if all(s is GameStatus.DONE for s in sts):
            return ("played", results[g1], results[g2])
        if (GameStatus.VOID in sts and (w in dq or b in dq)
                and all(s in (GameStatus.DONE, GameStatus.VOID) for s in sts)):
            return ("voided",)
        return None

    def _round_boards(self, r, payload, status, results, dq):
        states = [self._board_state(r, i, w, b, status, results, dq)
                  for i, (w, b) in enumerate(payload["pairings"], start=1)]
        return None if any(s is None for s in states) else states

    def _round_complete(self, r: int) -> bool:
        rounds, status, results = self._swiss_view()
        return self._round_boards(r, rounds[r], status, results, self._dq()) is not None

    def round_entries(self) -> list[RoundEntry]:
        with self._lock:
            rounds, status, results = self._swiss_view()
            dq = self._dq()
            entries: list[RoundEntry] = []
            for r in sorted(rounds):
                payload = rounds[r]
                boards = self._round_boards(r, payload, status, results, dq)
                for (w, b), state in zip(payload["pairings"], boards or []):
                    if state[0] == "voided":
                        for team in (w, b):
                            pts = 0.0 if team in dq else self._bye_points
                            entries.append(RoundEntry(team, r, None, pts, False, 0))
                        continue
                    games = state[1:]
                    forfeit = any(g.termination is Termination.FORFEIT for g in games)
                    for team, other in ((w, b), (b, w)):
                        pts = sum(g.points(team) for g in games)
                        wins = sum(1 for g in games
                                   if g.termination is not Termination.FORFEIT
                                   and g.result != "1/2-1/2" and g.points(team) == 1.0)
                        entries.append(RoundEntry(team, r, other, pts, not forfeit, wins))
                if payload.get("bye"):      # a bye needs no game, so it counts at once
                    entries.append(RoundEntry(payload["bye"], r, None, self._bye_points, False, 0))
            return entries

    def standings(self) -> list[StandingRow]:
        with self._lock:
            return compute_standings(self.store.teams(), self.round_entries())

    # ------------------------------------------------------------ swiss: pairing
    def _pair_round(self, r: int) -> None:
        dq = self._dq()
        eligible = [t.team_id for t in self.store.teams() if t.team_id not in dq]
        if len(eligible) < 2:
            raise TournamentError(f"round {r}: fewer than 2 eligible teams")
        if r == 1:
            ranking = eligible                      # draw order
        else:
            ranking = [row.team_id for row in self.standings() if row.team_id not in dq]
        scores = {tid: 0.0 for tid in ranking}
        for e in self.round_entries():
            if e.team_id in scores and e.round < r:
                scores[e.team_id] += e.points
        played, had_bye, game1_whites = set(), set(), defaultdict(int)
        for rr, payload in self._swiss_rounds_stored().items():
            if rr >= r:
                continue
            for w, b in payload["pairings"]:
                played.add(frozenset((w, b)))
                game1_whites[w] += 1
            if payload.get("bye"):
                had_bye.add(payload["bye"])
        try:
            pairings, bye = swiss.pair_round(r, ranking, scores, played, had_bye,
                                             dict(game1_whites), self._bye_points)
        except swiss.PairingError as e:
            raise TournamentError(str(e)) from e
        self.store.save_round(Stage.SWISS, r, {
            "pairings": [[p.first_white, p.first_black] for p in pairings],
            "bye": bye.team_id if bye else None})

    def _ensure_swiss_games(self) -> list[GameSpec]:
        existing = {s.game_id for s, _ in self.store.games(stage=Stage.SWISS)}
        missing = [s for r, p in sorted(self._swiss_rounds_stored().items())
                   for s in self._swiss_specs(r, p) if s.game_id not in existing]
        if missing:
            self.store.add_games(missing)
        return missing

    # ------------------------------------------------------------ advance
    def advance(self) -> list[GameSpec]:
        with self._lock:
            added: list[GameSpec] = []
            if self._seeds() is None:
                rounds = self._swiss_rounds_stored()
                last = max(rounds, default=0)
                if last == 0:
                    self._pair_round(1)
                elif last < self._swiss_rounds and self._round_complete(last):
                    self._pair_round(last + 1)
            added.extend(self._ensure_swiss_games())
            dq = self._dq()
            if dq:      # finish forfeits an earlier crash left half done
                self._forfeit_queued_games(
                    dq, lambda loser: f"{loser} disqualified: {self.store.disqualified()[loser]}",
                    stages={Stage.SWISS})
            ctl = self.store.get_control()
            if ctl.get("phase") != self.phase():
                self.store.set_control(phase=self.phase())
            return [s for s in added
                    if self._status(s.game_id) is GameStatus.QUEUED]

    def _status(self, game_id: str) -> GameStatus:
        for s, st in self.store.games():
            if s.game_id == game_id:
                return st
        raise TournamentError(f"unknown game {game_id}")

    def on_result(self, result: GameResult) -> None:
        with self._lock:
            if self._status(result.game_id) is not GameStatus.DONE:
                raise TournamentError(
                    f"on_result({result.game_id}) before store.record_result")
            self.store.log_event("game_result", {
                "game_id": result.game_id, "result": result.result,
                "termination": result.termination.value})

    # ------------------------------------------------------------ forfeits
    def _record_forfeit(self, spec: GameSpec, winner: str, reason: str) -> None:
        res = forfeit_result(spec.game_id, winner, spec.white, spec.black, reason)
        try:
            self.store.record_result(res, forfeit_pgn(res), {"reason": reason})
        except StoreError:
            # lost a race with the scheduler recording the same game; fine if it is done now
            if self._status(spec.game_id) is not GameStatus.DONE:
                raise

    def _forfeit_queued_games(self, teams: set[str], reason_for, stages=None,
                              include_needs_admin: bool = False) -> list[str]:
        """Forfeit every unstarted game that involves one of `teams`; the other side wins."""
        done = []
        for spec, st in self.store.games():
            if stages is not None and spec.stage not in stages:
                continue
            if not ({spec.white, spec.black} & teams):
                continue
            if st is GameStatus.QUEUED or (include_needs_admin and st is GameStatus.NEEDS_ADMIN):
                loser = spec.white if spec.white in teams else spec.black
                winner = spec.black if loser == spec.white else spec.white
                self._record_forfeit(spec, winner, reason_for(loser))
                done.append(spec.game_id)
        return done

    # ------------------------------------------------------------ disqualify
    def disqualify(self, team_id: str, reason: str, void: bool = False) -> list[str]:
        with self._lock:
            if team_id not in {t.team_id for t in self.store.teams()}:
                raise TournamentError(f"unknown team {team_id}")
            self.store.set_disqualified(team_id, reason)
            note = f"{team_id} disqualified: {reason}"
            affected: set[str] = set()
            if void:
                for spec, st in self.store.games(stage=Stage.SWISS):
                    if team_id in (spec.white, spec.black) and st is GameStatus.DONE:
                        self.store.void_game(spec.game_id, note)
                        affected.add(spec.game_id)
            affected.update(self._forfeit_queued_games(
                {team_id}, lambda _loser: note, include_needs_admin=True))
            for spec, st in self.store.games():
                if st is GameStatus.RUNNING and team_id in (spec.white, spec.black):
                    affected.add(spec.game_id)      # the scheduler aborts and forfeits these
            ordered = [s.game_id for s, _ in self.store.games() if s.game_id in affected]
            self.store.log_event("disqualify", {
                "team_id": team_id, "reason": reason, "void": void, "games": ordered})
            return ordered

    # ------------------------------------------------------------ rerun
    def rerun(self, game_id: str, force: bool = False) -> None:
        with self._lock:
            games = {s.game_id: (s, st) for s, st in self.store.games()}
            if game_id not in games:
                raise TournamentError(f"unknown game {game_id}")
            spec, st = games[game_id]
            if st not in (GameStatus.DONE, GameStatus.NEEDS_ADMIN):
                raise TournamentError(
                    f"cannot rerun {game_id}: status is {st.value}, only done or needs_admin")
            dq = self._dq() & {spec.white, spec.black}
            if dq:
                raise TournamentError(
                    f"cannot rerun {game_id}: {sorted(dq)[0]} is disqualified")
            if not force:
                later = self._later_work(spec, games)
                if later:
                    raise TournamentError(
                        f"cannot rerun {game_id}: {later} already exists "
                        f"(use force to keep the later pairings and rerun anyway)")
            if st is GameStatus.DONE:
                self.store.void_game(game_id, "rerun")
            self.store.requeue(game_id)
            self.store.log_event("rerun", {"game_id": game_id, "force": force})

    def _later_work(self, spec: GameSpec, games: dict) -> str | None:
        """A description of work that depends on `spec`'s result, or None."""
        if spec.stage is Stage.SWISS:
            if any(r > spec.round for r in self._swiss_rounds_stored()):
                return "a later Swiss round"
            if self._seeds() is not None:
                return "the knockout"
            return None
        mine = _KO_ROUND[spec.stage]
        if any(s.stage is not Stage.SWISS and _KO_ROUND[s.stage] > mine for s, _ in games.values()):
            return "a later knockout stage"
        if not spec.armageddon and f"{spec.match_id}-ARM" in games:
            return "this match's Armageddon"
        return None

    # ------------------------------------------------------------ the rest (later)
    def bracket(self):
        raise NotImplementedError

    def champion(self):
        return None
