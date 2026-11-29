"""Shared data contracts for the arena. CONTRACT FILE: only the orchestrator edits it.

Every module (swiss, standings, knockout, store, scheduler, tournament, server)
exchanges these types. Keep them plain, immutable where possible, and JSON-friendly
(see `to_dict` helpers on the consumers' side).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class Color(str, Enum):
    WHITE = "white"
    BLACK = "black"


class Termination(str, Enum):
    # Decisive by rules
    CHECKMATE = "checkmate"
    # Draws (automatic, no claims; see PLAN §0)
    STALEMATE = "stalemate"
    INSUFFICIENT_MATERIAL = "insufficient_material"
    THREEFOLD = "threefold_repetition"
    FIFTY_MOVES = "fifty_moves"
    PLY_CAP = "ply_cap"
    # Losses for the offending bot
    TIME_FORFEIT = "time_forfeit"
    ILLEGAL_MOVE = "illegal_move"
    INVALID_OUTPUT = "invalid_output"      # malformed/oversized/unsolicited/wrong id/bad UCI
    BAD_RETURN = "bad_return"              # get_move returned something that is not a chess.Move
    EXCEPTION = "exception"                # get_move raised
    CRASH = "crash"                        # process/container died, EOF
    STARTUP_FAILURE = "startup_failure"    # import error or no `ready` within startup budget
    # Administrative
    FORFEIT = "forfeit"                    # opponent disqualified / did not play
    ABORTED = "aborted"                    # infrastructure fault; game is re-queued, never scored


LOSS_TERMINATIONS = frozenset({
    Termination.TIME_FORFEIT, Termination.ILLEGAL_MOVE, Termination.INVALID_OUTPUT,
    Termination.BAD_RETURN, Termination.EXCEPTION, Termination.CRASH,
    Termination.STARTUP_FAILURE, Termination.FORFEIT,
})
DRAW_TERMINATIONS = frozenset({
    Termination.STALEMATE, Termination.INSUFFICIENT_MATERIAL, Termination.THREEFOLD,
    Termination.FIFTY_MOVES, Termination.PLY_CAP,
})


class GameStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    ABORTED = "aborted"          # infra fault, will be re-queued (retry count tracked by store)
    VOID = "void"                # annulled by rerun or dq --void; not counted
    NEEDS_ADMIN = "needs_admin"  # exceeded retries / crashed the worker twice


class Stage(str, Enum):
    SWISS = "swiss"
    QF = "qf"
    SF = "sf"
    FINAL = "final"


@dataclass(frozen=True)
class TimeControl:
    base: float = 30.0       # seconds
    increment: float = 0.5   # seconds, Fischer, added after each completed move


@dataclass(frozen=True)
class Team:
    team_id: str             # slug, [a-z0-9-]{1,32}, unique
    name: str                # display name (untrusted text: render with textContent)
    draw_order: int          # seeded random order used as initial seed / final lot
    snapshot: Optional[str] = None   # path to immutable snapshot dir, set after check passes


@dataclass(frozen=True)
class GameSpec:
    """Everything a worker needs to play one game."""
    game_id: str             # e.g. "S2-P3-G1", "QF1-G2", "F-G4", "SF2-ARM"
    stage: Stage
    round: int               # Swiss round number (1-based); knockout: 1=QF, 2=SF, 3=Final
    match_id: str            # groups the games of one pairing/match, e.g. "S2-P3", "QF1"
    white: str               # team_id
    black: str               # team_id
    opening_index: int       # 0 = start position, 1..10 = harness.openings.OPENINGS[i-1]
    tc_white: TimeControl = TimeControl()
    tc_black: TimeControl = TimeControl()
    ply_cap: int = 150
    armageddon: bool = False  # draw => black wins the match


@dataclass(frozen=True)
class GameResult:
    game_id: str
    white: str
    black: str
    result: str              # "1-0", "0-1", "1/2-1/2"
    termination: Termination
    plies: int
    white_time_left: float
    black_time_left: float
    detail: str = ""         # human-readable reason, e.g. "illegal move e7e8 in <fen>"
    pgn_path: Optional[str] = None

    def points(self, team_id: str) -> float:
        if self.result == "1/2-1/2":
            return 0.5
        winner = self.white if self.result == "1-0" else self.black
        return 1.0 if team_id == winner else 0.0


@dataclass(frozen=True)
class RoundEntry:
    """One team's outcome in one Swiss round. Standings are derived ONLY from these.

    played=False covers bye, forfeit win/loss and voided rounds: such rounds count in
    Buchholz as a virtual opponent with the team's own final score and add 0 to SB.
    """
    team_id: str
    round: int
    opponent: Optional[str]  # None for a bye
    points: float            # 0..2 game points scored this round
    played: bool
    wins: int = 0            # games won over the board this round


@dataclass(frozen=True)
class Pairing:
    round: int
    first_white: str         # White in game 1, Black in game 2
    first_black: str


@dataclass(frozen=True)
class Bye:
    round: int
    team_id: str
    points: float = 1.0      # PLAN §0: bye = 1 game point


@dataclass(frozen=True)
class StandingRow:
    rank: int
    team_id: str
    score: float
    buchholz: float
    head_to_head: Optional[float]  # None when not applicable to this tie group
    sonneborn_berger: float
    wins: int
    draw_order: int


@dataclass
class MatchState:
    """Knockout match between two seeds."""
    match_id: str            # "QF1".."QF4", "SF1","SF2", "F"
    stage: Stage
    high_seed: Optional[str]  # None = empty slot (bye)
    low_seed: Optional[str]
    games: list = field(default_factory=list)   # list[GameResult]
    armageddon: Optional[GameResult] = None
    winner: Optional[str] = None
