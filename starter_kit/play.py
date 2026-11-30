"""Play games between two bots on your own computer (no Docker needed).

    python play.py BOT_A BOT_B [--games N] [--opening K|all|random] [--tc 30+0.5]
                   [--ply-cap 150] [--pace 0] [--pgn out.pgn] [--seed S] [--quiet]

BOT_A and BOT_B are a folder containing bot.py (e.g. bots/minimax_bot) or the path to a bot.py.
It uses the same runner, protocol and clock rules as the tournament. Colours alternate:
game 1 has BOT_A as White.

Exit code: 0 all games completed, 1 bad usage, 2 if any game was aborted.

Known difference from the tournament: locally, a bot that never reads stdin can block the
referee, while the tournament sandbox can't be blocked that way. Press Ctrl+C to stop.
"""
from __future__ import annotations

import argparse
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from harness.game import GameConfig, GameOutcome, play_game  # noqa: E402
from harness.openings import OPENINGS, opening_moves  # noqa: E402
from harness.transport import SubprocessTransport, runner_command  # noqa: E402

# Terminations where a bot lost through its own fault (show its stderr).
LOSS_REASONS = frozenset({"illegal_move", "time_forfeit", "invalid_output", "bad_return",
                          "exception", "crash", "startup_failure"})
WHITE, BLACK = "white", "black"


class UsageError(Exception):
    pass


def resolve_bot(arg: str) -> str:
    """Folder containing bot.py, from a folder path or a path to bot.py."""
    path = os.path.abspath(arg)
    if os.path.isfile(path):
        if os.path.basename(path) != "bot.py":
            raise UsageError(f"{arg}: a file must be named bot.py (or pass its folder)")
        return os.path.dirname(path)
    if os.path.isdir(path):
        if not os.path.isfile(os.path.join(path, "bot.py")):
            raise UsageError(f"{arg}: no bot.py found in this folder")
        return path
    raise UsageError(f"{arg}: not found (expected a folder containing bot.py, or a bot.py file)")


def parse_tc(text: str) -> tuple[float, float]:
    try:
        base, _, inc = text.partition("+")
        return float(base), float(inc or 0)
    except ValueError:
        raise UsageError(f"bad --tc {text!r}; use BASE+INC in seconds, e.g. 30+0.5") from None


def opening_for(spec: str, game_no: int, rng: random.Random) -> int:
    """Opening for one game; the two colours of a pair (games 1+2, 3+4, ...) share it."""
    if spec == "all":
        return ((game_no - 1) // 2) % len(OPENINGS) + 1
    if spec == "random":
        return rng.randint(1, len(OPENINGS))
    try:
        k = int(spec)
    except ValueError:
        raise UsageError(f"bad --opening {spec!r}; use 0..10, all or random") from None
    if not 0 <= k <= len(OPENINGS):
        raise UsageError(f"bad --opening {spec!r}; use 0..{len(OPENINGS)}, all or random")
    return k


def openings_list(spec: str, games: int, rng: random.Random) -> list[int]:
    """Opening index per game, drawn once per colour-swapped pair (like the tournament)."""
    drawn: dict[int, int] = {}
    out = []
    for g in range(1, games + 1):
        pair = (g - 1) // 2
        if pair not in drawn:
            drawn[pair] = opening_for(spec, g, rng)
        out.append(drawn[pair])
    return out


def tail_lines(text: str, n: int = 20) -> list[str]:
    return text.rstrip().splitlines()[-n:]


def run_game(white_dir: str, black_dir: str, white_name: str, black_name: str, *,
             opening: int = 0, base: float = 30.0, inc: float = 0.5, ply_cap: int = 150,
             pace: float = 0.0, round_no: int = 1) -> GameOutcome:
    cfg = GameConfig(
        book=opening_moves(opening), white_base=base, white_inc=inc, black_base=base,
        black_inc=inc, ply_cap=ply_cap, pace=pace, startup_timeout=10.0,
        headers={"Event": "Local match", "White": white_name, "Black": black_name,
                 "Round": str(round_no)})
    return play_game(SubprocessTransport(runner_command(white_dir)),
                     SubprocessTransport(runner_command(black_dir)), cfg)


def loser_color(outcome: GameOutcome) -> str | None:
    return {"1-0": BLACK, "0-1": WHITE}.get(outcome.result)


def describe(outcome: GameOutcome, game_no: int, white_name: str) -> list[str]:
    """Lines to print for a finished game: the summary line, and fault details if any."""
    c = outcome.clocks
    lines = [f"Game {game_no}: {white_name} (W) {outcome.result or '*'} {outcome.termination}"
             f" | {outcome.plies} plies | clocks {c['white']:.1f}s / {c['black']:.1f}s"]
    if outcome.termination in LOSS_REASONS or outcome.termination == "aborted":
        lines.append(f"  detail: {outcome.detail}")
        loser = loser_color(outcome)
        for color in ([loser] if loser else [WHITE, BLACK]):
            info = outcome.exit_info.get(color)
            if info and info.stderr_tail.strip():
                lines.append(f"  stderr of the {color} bot (last 20 lines):")
                lines += ["    " + ln for ln in tail_lines(info.stderr_tail)]
    return lines


def think_times(outcome: GameOutcome, color: str) -> list[float]:
    return [r.elapsed for r in outcome.records if r.color == color]


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(prog="play.py", description="Play two bots against each other.")
    ap.add_argument("bot_a")
    ap.add_argument("bot_b")
    ap.add_argument("--games", type=int, default=2)
    ap.add_argument("--opening", default="0", help="0..10, all, or random (default 0)")
    ap.add_argument("--tc", default="30+0.5", help="BASE+INC seconds (default 30+0.5)")
    ap.add_argument("--ply-cap", type=int, default=150)
    ap.add_argument("--pace", type=float, default=0.0)
    ap.add_argument("--pgn", help="append every game to this file")
    ap.add_argument("--seed", type=int)
    ap.add_argument("--quiet", action="store_true", help="don't print each game's PGN")
    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code in (0, None) else 1
    try:
        if args.games < 1:
            raise UsageError("--games must be at least 1")
        dir_a, dir_b = resolve_bot(args.bot_a), resolve_bot(args.bot_b)
        base, inc = parse_tc(args.tc)
        rng = random.Random(args.seed)
        openings = openings_list(args.opening, args.games, rng)
    except UsageError as exc:
        print(f"play.py: error: {exc}", file=sys.stderr)
        return 1

    name_a, name_b = os.path.basename(dir_a), os.path.basename(dir_b)
    if name_a == name_b:
        name_a, name_b = name_a + " (A)", name_b + " (B)"
    wins = draws = losses = 0
    times: dict[str, list[float]] = {"A": [], "B": []}
    aborted = False
    try:
        for g in range(1, args.games + 1):
            a_white = g % 2 == 1
            wd, bd = (dir_a, dir_b) if a_white else (dir_b, dir_a)
            wn, bn = (name_a, name_b) if a_white else (name_b, name_a)
            out = run_game(wd, bd, wn, bn, opening=openings[g - 1], base=base, inc=inc,
                           ply_cap=args.ply_cap, pace=args.pace, round_no=g)
            for line in describe(out, g, wn):
                print(line)
            if out.termination == "aborted":
                aborted = True
            elif out.result == "1/2-1/2":
                draws += 1
            elif (out.result == "1-0") == a_white:
                wins += 1
            else:
                losses += 1
            times["A"] += think_times(out, WHITE if a_white else BLACK)
            times["B"] += think_times(out, BLACK if a_white else WHITE)
            if not args.quiet:
                print(out.pgn)
            if args.pgn:
                with open(args.pgn, "a", encoding="utf-8") as fh:
                    fh.write(out.pgn.rstrip() + "\n\n")
            sys.stdout.flush()
    except KeyboardInterrupt:
        print("\nInterrupted; bot processes stopped.", file=sys.stderr)
        return 130

    score = wins + draws / 2
    print(f"Summary: {name_a} {score:g} / {wins + draws + losses} vs {name_b}"
          f"  (W{wins} D{draws} L{losses} for {name_a})")
    for key, name in (("A", name_a), ("B", name_b)):
        t = times[key]
        avg, mx = (sum(t) / len(t), max(t)) if t else (0.0, 0.0)
        print(f"  {name}: think time avg {avg * 1000:.0f} ms, max {mx * 1000:.0f} ms ({len(t)} moves)")
    return 2 if aborted else 0


if __name__ == "__main__":
    sys.exit(main())
