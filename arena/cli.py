"""Admin CLI: `python -m arena <command>` (PLAN 2.7).

The runner (`start`) and the admin commands talk only through the SQLite store: admin
commands go into the commands table and the runner applies them on its next tick (or as soon
as it starts, if it isn't running). That works whether the runner is up or down, and there is
no network admin surface.

    start [--parallel N] [--fresh]       start or resume (blocks); --fresh starts over;
          [--host H] [--port P]         serves the live display (--no-display: don't)
    status [--json]                      phase, games, problems, standings
    pause [--now] | resume
    set-parallel N                       1..8, live
    rerun GAME_ID [--force]
    dq TEAM --reason TEXT [--void]
    export [--out DIR]                   standings / bracket / games as CSV + JSON
    import ZIP|DIR --team ID [--name N]  copy a submission in and register the team
    check [TEAM ...] [--parallel N]      static rules + 2 sandboxed smoke games -> reports
    demo [--parallel N]                  8 baseline bots, sandboxed, on the live display
    dryrun [--parallel N]                15 dummy bots end to end, with assertions (M9)
    export-kit [--out ZIP]               dist/starter_kit.zip for participants
    anticheat [--stockfish P] [--refs D] engine match rate + code similarity (evidence only)
    bench-timing [--levels 4,3,2]        timing study in the sandbox (WSL/Linux)
    timing-report [--bench F] [--md OUT] study + latest tournament timings -> recommended N
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path

import arena  # noqa: F401  (puts starter_kit/ on sys.path)
from arena.config import ConfigError, load_config
from arena.models import GameStatus, Team
from arena.runlock import RunnerLock, RunnerLocked
from arena.store import Store, StoreError
from arena.tournament import Tournament

WAIT = 3.0     # seconds an admin command waits for the runner's acknowledgement


class _PlainFactory:
    """--unsafe-no-sandbox: bots as plain subprocesses. Development only (picklable)."""

    def __call__(self, snapshot_dir, cpu, run_id, game_id, color):
        from harness.transport import SubprocessTransport, runner_command
        return SubprocessTransport(runner_command(snapshot_dir))


def _no_sweep(run_id, game_id=None):
    return []


def _stamp() -> str:
    return time.strftime("%H:%M:%S")


def one_line(text, limit: int = 200) -> str:
    """Untrusted text (team names, bot error text) as one printable line: no escape codes,
    no newlines that could forge console output."""
    return "".join(ch if ch.isprintable() else " " for ch in str(text))[:limit]


def console_sink(etype: str, data: dict) -> None:
    """Short progress lines for the organiser's terminal (no per-move spam)."""
    if etype == "game_start":
        print(f"{_stamp()} [slot {data['slot'] + 1}] {data['game_id']}: "
              f"{one_line(data['white']['name'], 40)} (W) vs "
              f"{one_line(data['black']['name'], 40)} (B)", flush=True)
    elif etype == "game_end":
        print(f"{_stamp()} [slot {data['slot'] + 1}] {data['game_id']}: "
              f"{data['result'] or '*'} {data['termination']}"
              + (f" ({one_line(data['detail'], 120)})" if data.get("detail") else ""),
              flush=True)
    elif etype == "layout":
        print(f"{_stamp()} parallel = {data['parallel']}", flush=True)
    elif etype == "status":
        paused = " PAUSED" if data["paused"] else ""
        msg = f": {one_line(data['message'], 300)}" if data.get("message") else ""
        print(f"{_stamp()} status {data['phase']} round {data['round']}{paused}{msg}",
              flush=True)


# ----------------------------------------------------------------------------- helpers

def _results_dir(args, cfg) -> Path:
    return Path(args.results or cfg["run"]["results_dir"])


_OPENED: list[Store] = []     # closed by main(), so Windows can move the files afterwards


def _open(args, cfg, must_exist: bool = True) -> Store:
    d = _results_dir(args, cfg)
    if must_exist and not (d / "tournament.db").exists():
        raise SystemExit(f"error: no tournament in {d} (nothing imported or started yet)")
    store = Store(d)
    _OPENED.append(store)
    return store


def _admin(store: Store, name: str, cmd_args: dict, wait: float) -> int:
    cid = store.enqueue_command(name, cmd_args)
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        c = store.command(cid)
        if c and c["done"]:
            print(c["message"])
            return 0 if c["ok"] else 1
        time.sleep(0.1)
    print(f"queued as command #{cid}: the runner applies it on its next tick, "
          f"or when it starts")
    return 0


def _status_dict(store: Store, t: Tournament, cfg: dict) -> dict:
    ctl = store.get_control()
    rows = store.game_rows()
    stage, rnd = t.current()
    return {
        "title": cfg["tournament"]["name"], "run_id": ctl["run_id"], "phase": t.phase(),
        "stage": stage.value, "round": rnd, "paused": bool(ctl["paused"]),
        "parallel": ctl["parallel"] or cfg["run"]["parallel"],
        "games": dict(Counter(r["status"] for r in rows)),
        "needs_admin": [r for r in rows if r["status"] == GameStatus.NEEDS_ADMIN.value],
        "retried": [r for r in rows if r["retries"] and r["status"] != "needs_admin"],
        "pending_commands": [{"id": i, "name": n, "args": a}
                             for i, n, a in store.pending_commands()],
        "disqualified": store.disqualified(),
        "teams": len(store.teams()),
        "standings": t.display_standings() if t.phase() != "setup" else [],
        "champion": t.champion(),
    }


# ----------------------------------------------------------------------------- commands

_FRESH_MOVE = ("tournament.db", "tournament.db-wal", "tournament.db-shm", "pgn", "games",
               "all_games.pgn", "export")


def _fresh(d: Path) -> str | None:
    """Start over keeping the teams: the old tournament moves to <results>/old-<time>/.

    Teams (ids, names, draw order, accepted snapshots) are carried over; disqualifications,
    games, results and controls are not. Nothing is deleted. The caller holds the runner lock.
    Returns the old run_id (its containers should be swept), or None if there was nothing.
    """
    if not (d / "tournament.db").exists():
        return None
    old = Store(d)
    teams = old.teams()
    old_run = old.get_control()["run_id"]
    old.close()
    backup = d / f"old-{time.strftime('%Y%m%d-%H%M%S')}"
    backup.mkdir()
    for name in _FRESH_MOVE:
        if (d / name).exists():
            os.replace(d / name, backup / name)
    new = Store(d)
    for t in teams:
        new.add_team(Team(t.team_id, t.name, t.draw_order, t.snapshot))
    new.close()
    print(f"previous tournament moved to {backup}; {len(teams)} teams kept")
    return old_run


def _tee(*sinks):
    def sink(etype: str, data: dict) -> None:
        for f in sinks:
            f(etype, data)
    return sink


def _display(args, cfg):
    from arena.server import DisplayServer
    host = args.host or cfg["display"]["host"]
    port = args.port if args.port is not None else cfg["display"]["port"]
    return DisplayServer(None, host=host, port=port)


def _serve(display, snapshot_fn) -> None:
    """Start the live display; a busy port is a warning, never a reason to stop the event."""
    display.snapshot_fn = snapshot_fn
    try:
        display.start()
    except OSError as exc:
        print(f"WARNING: live display not started on {display.host}:{display.port}: {exc}",
              file=sys.stderr)
        return
    print(f"{_stamp()} live display: {display.url}", flush=True)


def cmd_start(args, cfg) -> int:
    d = _results_dir(args, cfg)
    if not (d / "tournament.db").exists():
        raise SystemExit(f"error: no tournament in {d} (nothing imported or started yet)")
    try:
        lock = RunnerLock(d).acquire()
    except RunnerLocked as exc:
        raise SystemExit(f"error: {exc}") from None
    try:
        return _start_locked(args, cfg, d)
    finally:
        lock.release()


def _start_locked(args, cfg, d: Path) -> int:
    old_run = _fresh(d) if args.fresh else getattr(args, "old_run", None)
    store = _open(args, cfg)
    t = Tournament(store, cfg)
    teams = store.teams()
    if len(teams) < 2:
        raise SystemExit("error: fewer than 2 teams registered: import submissions first")
    dq = store.disqualified()
    missing = [x.team_id for x in teams if not x.snapshot and x.team_id not in dq]
    if missing:
        raise SystemExit(f"error: no accepted submission for: {', '.join(missing)}")
    if args.parallel is not None:
        store.set_control(parallel=args.parallel)
    from arena.scheduler import DockerFactory, Scheduler
    display = None if args.no_display else _display(args, cfg)
    sink = console_sink if display is None else _tee(console_sink, display.sink)
    if args.unsafe_no_sandbox:
        print("WARNING: --unsafe-no-sandbox runs bots as plain processes on this machine. "
              "Development only; never with untrusted code.", file=sys.stderr)
        sched = Scheduler(store, t, cfg, transport_factory=_PlainFactory(),
                          event_sink=sink, ncpu=os.cpu_count() or 2,
                          sweeper=_no_sweep)
    else:
        from arena.sandbox import build
        from arena.sandbox.docker_transport import sweep
        build.ensure_image(allow_build=True)
        # Run on the content-hash tag: a rebuild of arena-bot:1 mid-event can't switch harness.
        image = f"{build.IMAGE_REPO}:{build.current_hash()}"
        if build.image_hash(image=image) != build.current_hash():
            raise SystemExit(f"error: image {image} is missing; run python -m arena.sandbox.build")
        if old_run:
            sweep(old_run)                     # containers of the run --fresh replaced
        sched = Scheduler(store, t, cfg, transport_factory=DockerFactory(image),
                          event_sink=sink)
    print(f"{_stamp()} {cfg['tournament']['name']}: {len(teams)} teams, run {sched.run_id[:8]}, "
          f"parallel {sched.parallel} (Ctrl+C stops; `start` again resumes)", flush=True)
    if display is not None:
        _serve(display, sched.snapshot)
    try:
        sched.run()
    finally:
        if display is not None:
            display.stop()
    champ = t.champion()
    print(f"{_stamp()} " + (f"champion: {champ}" if champ else
                            "runner stopped; `python -m arena start` resumes"), flush=True)
    return 0


def cmd_status(args, cfg) -> int:
    store = _open(args, cfg)
    st = _status_dict(store, Tournament(store, cfg), cfg)
    if args.json:
        print(json.dumps(st, indent=1))
        return 0
    print(f"{st['title']}  (run {st['run_id'][:8]}, {st['teams']} teams)")
    print(f"phase: {st['phase']}  stage: {st['stage']} round {st['round']}  "
          f"paused: {'yes' if st['paused'] else 'no'}  parallel: {st['parallel']}")
    print("games: " + (", ".join(f"{k} {v}" for k, v in sorted(st["games"].items()))
                       or "none yet"))
    for r in st["needs_admin"]:
        print(f"  NEEDS ADMIN {r['game_id']} (after {r['retries']} faults): {r['reason']}"
              f"  -> fix, then `rerun {r['game_id']}`")
    for r in st["retried"]:
        print(f"  retried {r['game_id']} x{r['retries']}: {r['reason']}")
    for c in st["pending_commands"]:
        print(f"  pending command #{c['id']}: {c['name']} {c['args'] or ''}")
    for team, why in st["disqualified"].items():
        print(f"  disqualified {team}: {why}")
    if st["standings"]:
        print(f"{'#':>2}  {'team':<16} {'name':<24} {'pts':>4} {'buch':>5} {'SB':>5} {'W':>2}")
        for r in st["standings"]:
            print(f"{r['rank']:>2}  {r['team_id']:<16} {str(r['name'])[:24]:<24} "
                  f"{r['score']:>4g} {r['buchholz']:>5g} {r['sonneborn_berger']:>5g} "
                  f"{r['wins']:>2}")
    if st["champion"]:
        print(f"champion: {st['champion']}")
    return 0


def cmd_pause(args, cfg) -> int:
    return _admin(_open(args, cfg), "pause_now" if args.now else "pause", {}, args.wait)


def cmd_resume(args, cfg) -> int:
    return _admin(_open(args, cfg), "resume", {}, args.wait)


def cmd_set_parallel(args, cfg) -> int:
    return _admin(_open(args, cfg), "set_parallel", {"n": args.n}, args.wait)


def cmd_rerun(args, cfg) -> int:
    store = _open(args, cfg)
    try:
        store.game(args.game_id)
    except StoreError:
        raise SystemExit(f"error: unknown game {args.game_id}") from None
    return _admin(store, "rerun", {"game_id": args.game_id, "force": args.force}, args.wait)


def cmd_dq(args, cfg) -> int:
    store = _open(args, cfg)
    if args.team not in {t.team_id for t in store.teams()}:
        raise SystemExit(f"error: unknown team {args.team}")
    return _admin(store, "dq", {"team_id": args.team, "reason": args.reason,
                                "void": args.void}, args.wait)


def _cell(value):
    """Spreadsheet formula guard for untrusted text in CSV cells."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", chr(9), chr(13)):
        return "'" + value
    return value


def cmd_export(args, cfg) -> int:
    store = _open(args, cfg)
    t = Tournament(store, cfg)
    out = Path(args.out) if args.out else _results_dir(args, cfg) / "export"
    out.mkdir(parents=True, exist_ok=True)
    standings = t.display_standings()
    (out / "standings.json").write_text(json.dumps(standings, indent=1), encoding="utf-8")
    with open(out / "standings.csv", "w", newline="", encoding="utf-8") as f:
        cols = ["rank", "team_id", "name", "score", "buchholz", "head_to_head",
                "sonneborn_berger", "wins", "draw_order"]
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows({k: _cell(v) for k, v in row.items()} for row in standings)
    (out / "bracket.json").write_text(json.dumps(t.display_bracket(), indent=1),
                                      encoding="utf-8")
    with open(out / "games.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["game_id", "white", "black", "result", "termination", "plies",
                    "white_time_left", "black_time_left", "detail"])
        for r in store.results():
            w.writerow([r.game_id, r.white, r.black, r.result, r.termination.value, r.plies,
                        f"{r.white_time_left:.3f}", f"{r.black_time_left:.3f}",
                        _cell(r.detail)])
    print(f"exported standings, bracket and games to {out}; PGNs are in "
          f"{store.dir / 'pgn'} and {store.dir / 'all_games.pgn'}")
    return 0


def cmd_import(args, cfg) -> int:
    from arena.checker import SubmissionError, import_submission
    store = _open(args, cfg, must_exist=False)
    try:
        d = import_submission(args.src, args.team, args.name or args.team, store, cfg)
    except SubmissionError as exc:
        print(f"REJECTED {args.team}: {one_line(exc, 300)}", file=sys.stderr)
        return 1
    print(f"imported {args.team} into {d}; next: python -m arena check {args.team}")
    return 0


def cmd_check(args, cfg) -> int:
    from arena.checker import check_all
    store = _open(args, cfg)
    known = {t.team_id for t in store.teams()}
    unknown = [t for t in args.teams if t not in known]
    if unknown:
        raise SystemExit(f"error: unknown team(s): {', '.join(unknown)}")
    factory = sweeper = None
    if args.unsafe_no_sandbox:
        print("WARNING: --unsafe-no-sandbox runs bots as plain processes on this machine. "
              "Development only; never with untrusted code.", file=sys.stderr)
        factory, sweeper = _PlainFactory(), _no_sweep
    if args.allow_unchecked:
        print("WARNING: --allow-unchecked admits bots that break the static rules "
              "(dry runs only).", file=sys.stderr)
    single = len(args.teams) == 1
    # A check must not share CPUs with live games, nor swap a team's code mid-event (PLAN 2.2).
    phase = Tournament(store, cfg).phase()
    first_cpu, parallel = 1, args.parallel
    lock = None
    try:
        lock = RunnerLock(store.dir).acquire()
    except RunnerLocked:
        lock = None
    if (lock is None or phase != "setup") and not args.force_midevent:
        if lock is not None:
            lock.release()
        raise SystemExit("error: the tournament has started (or a runner is live): a check now "
                         "would share CPUs with live games and change a team's code for its "
                         "later games. Use --force-midevent if that is really intended.")
    if factory is None:                        # sandbox: clamp to Docker's CPUs
        from arena.sandbox.cpus import available_cpus
        ncpu = available_cpus()
        if args.force_midevent and phase != "setup":
            live = store.get_control()["parallel"] or cfg["run"]["parallel"]
            first_cpu = 1 + live               # CPUs above the tournament's slots
        room = ncpu - first_cpu
        if room < 1:
            if lock is not None:
                lock.release()
            raise SystemExit(f"error: no spare CPU for checks (Docker has {ncpu}, CPUs "
                             f"0..{first_cpu - 1} are taken)")
        parallel = min(parallel, room)
    if args.force_midevent and phase != "setup":
        print("WARNING: mid-event check: a PASS changes this team's code for its later games.",
              file=sys.stderr)

    def show(rep) -> None:
        if single:
            print(rep.to_text())
        else:
            first = rep.to_text().splitlines()[0]
            print(f"{_stamp()} {first}", flush=True)

    try:
        reps = check_all(store, cfg, parallel=parallel, transport_factory=factory,
                         allow_unchecked=args.allow_unchecked, team_ids=args.teams or None,
                         on_report=show, sweeper=sweeper, first_cpu=first_cpu)
    finally:
        if lock is not None:
            lock.release()
    if not reps:
        print("nothing to check: import submissions first")
        return 1
    bad = [r.team_id for r in reps if not r.ok]
    print(f"{len(reps) - len(bad)}/{len(reps)} passed"
          + (f"; failed: {', '.join(bad)}" if bad else "")
          + f". Reports to paste back: {store.dir / 'checks'}/<team>.txt")
    return 1 if bad else 0


ROOT = Path(__file__).resolve().parents[1]
DEMO_TEAMS = [   # (team id, display name, bot folder relative to the repo)
    ("minimax", "Minimax Mike", "starter_kit/bots/minimax_bot"),
    ("greedy", "Greedy Gambit", "starter_kit/bots/greedy_bot"),
    ("random", "Random Rook", "starter_kit/bots/random_bot"),
    ("alpha-beta", "Alpha Beta Soup", "tests/dummy_bots/minimax_a"),
    ("deep-thought", "Deep Thought Jr", "tests/dummy_bots/minimax_b"),
    ("capture-club", "Capture Club", "tests/dummy_bots/greedy_a"),
    ("pawn-grabbers", "Pawn Grabbers", "tests/dummy_bots/greedy_b"),
    ("chaos-knights", "Chaos Knights", "tests/dummy_bots/random_a"),
]


def cmd_demo(args, cfg) -> int:
    """8 baseline bots in a separate results dir, sandboxed, with the live display."""
    from arena.checker import _seal_root, import_submission, make_snapshot
    d = Path(args.results or "results-demo")
    args.results = str(d)
    d.mkdir(parents=True, exist_ok=True)
    cfg["run"]["submissions_dir"] = str(d / "submissions")
    cfg["tournament"]["name"] = f"{cfg['tournament']['name']} (demo)"
    try:
        lock = RunnerLock(d).acquire()
    except RunnerLocked as exc:
        raise SystemExit(f"error: {exc}") from None
    try:
        if (d / "tournament.db").exists():
            args.old_run = _fresh(d)
        store = Store(d)
        for tid, name, rel in DEMO_TEAMS:
            sub = import_submission(ROOT / rel, tid, name, store, cfg)
            snap, _ = make_snapshot(sub, store.dir / "snapshots", tid)
            _seal_root(snap)
            store.set_snapshot(tid, str(snap.resolve()))
        store.close()
        print(f"demo: {len(DEMO_TEAMS)} baseline bots in {d}. To change the load live: "
              f"python -m arena --results {d} set-parallel N", flush=True)
        args.fresh = False
        return _start_locked(args, cfg, d)
    finally:
        lock.release()


def cmd_export_kit(args, cfg) -> int:
    from arena.kit import export_kit
    out = Path(args.out)
    try:
        export_kit(out, wheel=Path(args.wheel) if args.wheel else None,
                   vendor=not args.no_vendor)
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"wrote {out} ({out.stat().st_size // 1024} KB)")
    return 0


def cmd_anticheat(args, cfg) -> int:
    from arena.anticheat import run_anticheat
    return run_anticheat(args, cfg)


def cmd_bench_timing(args, cfg) -> int:
    from arena import bench_timing
    return bench_timing.main(["--levels", args.levels, "--games-per-slot",
                              str(args.games_per_slot), "--plies", str(args.plies),
                              "--pace", str(args.pace), "--out", args.out])


def cmd_timing_report(args, cfg) -> int:
    from arena.bench_timing import games_summary, report_markdown
    bench = None
    if args.bench and Path(args.bench).exists():
        bench = json.loads(Path(args.bench).read_text(encoding="utf-8"))
    res = _results_dir(args, cfg)
    games = games_summary(res) if (res / "games").is_dir() else None
    if bench is None and games is None:
        raise SystemExit(f"error: nothing to report: no {args.bench} and no {res / 'games'}")
    text = report_markdown(bench, games)
    if args.md:
        Path(args.md).write_text(text, encoding="utf-8")
        print(f"wrote {args.md}")
    print(text)
    return 0


def cmd_dryrun(args, cfg) -> int:
    from arena.dryrun import run_dryrun
    return run_dryrun(args, cfg)


# ----------------------------------------------------------------------------- parser

def _parallel(text: str) -> int:
    n = int(text)
    if not 1 <= n <= 8:
        raise argparse.ArgumentTypeError("must be 1..8")
    return n


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m arena", description="Chess bot arena admin.")
    ap.add_argument("--config", default="arena.toml", help="config file (default arena.toml)")
    ap.add_argument("--results", help="results dir (default: [run] results_dir)")
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="command")

    p = sub.add_parser("start", help="start or resume the tournament (blocks)")
    p.add_argument("--parallel", type=_parallel, help="games at once, 1..8 (stored)")
    p.add_argument("--fresh", action="store_true",
                   help="start over keeping the teams (old results move to <results>/old-*)")
    p.add_argument("--unsafe-no-sandbox", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--host", help="display bind address (default [display] host; "
                                  "0.0.0.0 = reachable from the LAN)")
    p.add_argument("--port", type=int, help="display port (default [display] port)")
    p.add_argument("--no-display", action="store_true", help="don't serve the live display")
    p.set_defaults(func=cmd_start)

    p = sub.add_parser("status", help="phase, games, problems, standings")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_status)

    def admin(name, func, help_):
        q = sub.add_parser(name, help=help_)
        q.add_argument("--wait", type=float, default=WAIT,
                       help=f"seconds to wait for the runner's answer (default {WAIT:g})")
        q.set_defaults(func=func)
        return q

    admin("pause", cmd_pause, "start nothing new (running games finish)").add_argument(
        "--now", action="store_true", help="also stop running games; they are replayed")
    admin("resume", cmd_resume, "resume after pause")
    admin("set-parallel", cmd_set_parallel, "change games at once, live").add_argument(
        "n", type=_parallel)
    q = admin("rerun", cmd_rerun, "void a game's result and play it again")
    q.add_argument("game_id")
    q.add_argument("--force", action="store_true",
                   help="even if later rounds exist (they keep their pairings)")
    q = admin("dq", cmd_dq, "disqualify a team")
    q.add_argument("team")
    q.add_argument("--reason", required=True)
    q.add_argument("--void", action="store_true", help="annul all their Swiss games")

    p = sub.add_parser("export", help="write standings/bracket/games CSV + JSON")
    p.add_argument("--out", help="output dir (default <results>/export)")
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("import", help="copy a submission (zip or folder) in and register it")
    p.add_argument("src")
    p.add_argument("--team", required=True, help="team id: a-z, 0-9 and -, up to 32 chars")
    p.add_argument("--name", help="display name (default: the team id)")
    p.set_defaults(func=cmd_import)

    p = sub.add_parser("check", help="static rules + sandboxed smoke games for teams")
    p.add_argument("teams", nargs="*", help="team ids (default: every imported team)")
    p.add_argument("--parallel", type=_parallel, default=2, help="checks at once (default 2)")
    p.add_argument("--allow-unchecked", action="store_true",
                   help="play the smoke games even with rule findings (never admits the team)")
    p.add_argument("--force-midevent", action="store_true",
                   help="check after the tournament started (uses CPUs above the live slots)")
    p.add_argument("--unsafe-no-sandbox", action="store_true", help=argparse.SUPPRESS)
    p.set_defaults(func=cmd_check)

    def runner_opts(q):
        q.add_argument("--parallel", type=_parallel, help="games at once, 1..8")
        q.add_argument("--unsafe-no-sandbox", action="store_true", help=argparse.SUPPRESS)
        q.add_argument("--host", help="display bind address")
        q.add_argument("--port", type=int, help="display port")
        q.add_argument("--no-display", action="store_true", help="don't serve the display")

    p = sub.add_parser("demo", help="8 baseline bots on the live display (results-demo/)")
    runner_opts(p)
    p.set_defaults(func=cmd_demo)

    p = sub.add_parser("dryrun", help="15 dummy bots end to end with assertions (results-dryrun/)")
    runner_opts(p)
    p.add_argument("--kill-after", type=int, default=None,
                   help="kill the runner once this many games are done, then resume "
                        "(default: half of Swiss round 2)")
    p.set_defaults(func=cmd_dryrun)

    p = sub.add_parser("export-kit", help="build dist/starter_kit.zip for participants")
    p.add_argument("--out", default="dist/starter_kit.zip")
    p.add_argument("--wheel", help="python-chess wheel to vendor (default: pip wheel)")
    p.add_argument("--no-vendor", action="store_true", help="leave out the offline wheel")
    p.set_defaults(func=cmd_export_kit)

    p = sub.add_parser("anticheat", help="engine match rate + code similarity (evidence)")
    p.add_argument("--stockfish", help="path to a UCI engine (skip the engine part if absent)")
    p.add_argument("--depth", type=int, default=12)
    p.add_argument("--phase", choices=["all", "swiss", "knockout"], default="all")
    p.add_argument("--pgn", help="analyse this PGN file instead of <results>/games")
    p.add_argument("--skip-plies", type=int, default=6, help="with --pgn: opening plies to skip")
    p.add_argument("--refs", help="reference corpus dir (one folder or .py per engine)")
    p.add_argument("--threshold", type=float, default=0.5)
    p.set_defaults(func=cmd_anticheat)

    p = sub.add_parser("bench-timing", help="timing study at several parallel levels (WSL)")
    p.add_argument("--levels", default="4,3,2")
    p.add_argument("--games-per-slot", type=int, default=3)
    p.add_argument("--plies", type=int, default=120)
    p.add_argument("--pace", type=float, default=0.25)
    p.add_argument("--out", default="results/bench/timing.json")
    p.set_defaults(func=cmd_bench_timing)

    p = sub.add_parser("timing-report", help="summarise the timing study + latest tournament")
    p.add_argument("--bench", default="results/bench/timing.json")
    p.add_argument("--md", help="also write the report as Markdown to this file")
    p.set_defaults(func=cmd_timing_report)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    try:
        return args.func(args, cfg)
    except StoreError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        while _OPENED:
            _OPENED.pop().close()
