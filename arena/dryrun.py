"""`python -m arena dryrun` (PLAN 3, M9): the 15 dummy bots end to end, with assertions.

1. Checker pass: every dummy bot is imported and checked; the rule-breaking ones must be
   rejected with the manifest's rule ids, the broken ones must fail their smoke games with the
   manifest's termination, and the normal ones must pass.
2. Tournament pass: every bot is admitted (as with --allow-unchecked) and the tournament runs
   in a child `start` process, which is killed hard once `--kill-after` games are done and
   then resumed. Afterwards:
     - no game is left queued, running, aborted or needs_admin; there is a champion
     - every broken bot lost every game it played, by its expected termination (or mated first)
     - the malicious bots' attempts (connect, write, fork, eval) all failed
     - the Swiss scores recomputed independently from the PGN files (+ byes) match the standings
     - with Docker: no arena container is left, and no other image or container changed
The report goes to <results>/dryrun_report.{txt,json}; exit code 0 only if everything held.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import chess.pgn

from arena.checker import _seal_root, check_all, import_submission, make_snapshot
from arena.models import LOSS_TERMINATIONS, GameStatus, Stage
from arena.store import Store
from arena.tournament import Tournament

ROOT = Path(__file__).resolve().parents[1]
DUMMY = ROOT / "tests" / "dummy_bots"
UNSAFE_SKIP = {"memory_hog", "network_bot", "file_writer_forker"}   # never run unsandboxed
POLL = 1.0
SWISS_ID = re.compile(r"^S\d+-")      # S<round>-B<board>-G<n>; SF1-G1 is a semi-final
RUN_TIMEOUT = 4 * 3600


class Checks:
    def __init__(self):
        self.items: list[tuple[bool, str]] = []

    def check(self, ok: bool, what: str) -> bool:
        self.items.append((bool(ok), what))
        print(f"  [{'ok' if ok else 'FAIL'}] {what}", flush=True)
        return bool(ok)

    @property
    def ok(self) -> bool:
        return all(ok for ok, _ in self.items)


def tid_of(name: str) -> str:
    return name.replace("_", "-")


def _docker_state() -> dict:
    def lines(*args):
        r = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            raise RuntimeError(f"docker {' '.join(args)} failed: {r.stderr.strip()[:200]}")
        return sorted(r.stdout.split())
    return {"images": lines("images", "-q", "--no-trunc"),
            "other_containers": [c for c in lines("ps", "-a", "-q", "--no-trunc")
                                 if c not in set(lines("ps", "-a", "-q", "--no-trunc",
                                                       "--filter", "label=arena.managed=1"))],
            "arena_containers": lines("ps", "-a", "-q", "--filter", "label=arena.managed=1")}


def _runner(args, d: Path) -> subprocess.Popen:
    cmd = [sys.executable, "-m", "arena", "--config", args.config, "--results", str(d),
           "start", "--no-display"]
    if args.parallel:
        cmd += ["--parallel", str(args.parallel)]
    if args.unsafe_no_sandbox:
        cmd.append("--unsafe-no-sandbox")
    log = open(d / "runner.log", "a", encoding="utf-8")
    log.write(f"\n=== {time.strftime('%H:%M:%S')} {' '.join(cmd)}\n")
    log.flush()
    return subprocess.Popen(cmd, cwd=str(ROOT), stdout=log, stderr=subprocess.STDOUT)


def _done_games(d: Path) -> int:
    s = Store(d)
    try:
        return sum(1 for r in s.game_rows() if r["status"] == GameStatus.DONE.value)
    finally:
        s.close()


def _pgn_scores(d: Path, name_to_id: dict, byes: dict) -> dict[str, float]:
    """Swiss game points from the PGN files alone (+ byes from the stored pairings)."""
    scores = {tid: 0.0 for tid in name_to_id.values()}
    for f in sorted((d / "pgn").glob("*.pgn")):
        if "." in f.stem:              # <game>.v<n>.pgn: a voided earlier result
            continue
        with open(f, encoding="utf-8") as fh:
            h = chess.pgn.read_headers(fh)
        if h is None or not SWISS_ID.match(h.get("GameId", "")):
            continue
        w, b = name_to_id[h["White"]], name_to_id[h["Black"]]
        res = h["Result"]
        if res == "1-0":
            scores[w] += 1
        elif res == "0-1":
            scores[b] += 1
        elif res == "1/2-1/2":
            scores[w] += 0.5
            scores[b] += 0.5
    for tid, pts in byes.items():
        scores[tid] += pts
    return scores


def run_dryrun(args, cfg) -> int:
    d = Path(args.results or "results-dryrun")
    if d.exists() and any(d.iterdir()):
        old = d.with_name(f"{d.name}-old-{time.strftime('%Y%m%d-%H%M%S')}")
        os.replace(d, old)
        print(f"previous dry run moved to {old}")
    d.mkdir(parents=True)
    cfg["run"]["submissions_dir"] = str(d / "submissions")
    docker = not args.unsafe_no_sandbox
    manifest = json.loads((DUMMY / "manifest.json").read_text(encoding="utf-8"))["bots"]
    if not docker:
        print("WARNING: --unsafe-no-sandbox: bots run as plain processes; the malicious "
              f"ones ({', '.join(sorted(UNSAFE_SKIP))}) are left out.", file=sys.stderr)
        manifest = [b for b in manifest if b["name"] not in UNSAFE_SKIP]
    bots = {tid_of(b["name"]): b for b in manifest}
    c = Checks()
    t0 = time.monotonic()
    before = _docker_state() if docker else None

    # ------------------------------------------------------------------ 1. checker pass
    print(f"dry run: {len(bots)} dummy bots in {d}", flush=True)
    store = Store(d)
    for tid, b in bots.items():
        import_submission(DUMMY / b["name"], tid, b["name"], store, cfg)
    factory = sweeper = None
    if not docker:
        from arena.cli import _no_sweep, _PlainFactory
        factory, sweeper = _PlainFactory(), _no_sweep
    print("checker pass:", flush=True)
    reps = {r.team_id: r for r in check_all(store, cfg, parallel=min(args.parallel or 4, 4),
                                             transport_factory=factory, sweeper=sweeper)}
    for tid, b in bots.items():
        r = reps[tid]
        rules = {f.rule for f in r.findings}
        if b["checker"] == "fail":
            c.check(not r.ok and set(b["rules"]) <= rules and not r.games,
                    f"checker rejects {tid} with {sorted(b['rules'])} (got {sorted(rules)})")
        elif b["outcome"] == "normal":
            c.check(r.ok, f"checker passes {tid}")
        else:
            faults = [g["termination"] for g in r.games if g.get("fault")]
            c.check(not r.ok and not rules and faults[:1] == [b["termination"]],
                    f"checker fails {tid} in its smoke games with {b['termination']} "
                    f"(got {faults})")

    # ------------------------------------------------------------------ 2. admit everyone
    for t in store.teams():
        if not t.snapshot:
            snap, _ = make_snapshot(d / "submissions" / t.team_id, d / "snapshots", t.team_id)
            _seal_root(snap)
            store.set_snapshot(t.team_id, str(snap.resolve()))
    snap_dirs = {t.team_id: t.snapshot for t in store.teams()}
    store.close()

    # ------------------------------------------------------------------ 3. kill + resume
    pairs = (len(bots) // 2) * 2
    kill_after = args.kill_after if args.kill_after is not None else pairs + pairs // 2
    print(f"tournament pass: runner killed after {kill_after} games, then resumed", flush=True)
    proc = _runner(args, d)
    deadline = time.monotonic() + RUN_TIMEOUT
    killed = False
    while proc.poll() is None and time.monotonic() < deadline:
        time.sleep(POLL)
        if _done_games(d) >= kill_after:
            proc.kill()
            proc.wait(timeout=60)
            killed = True
            break
    c.check(killed, f"runner killed mid-tournament after >= {kill_after} games")
    time.sleep(2.0)                    # workers notice the dead parent and stop their games
    proc = _runner(args, d)
    try:
        code = proc.wait(timeout=max(60.0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        proc.kill()
        code = None
    c.check(code == 0, f"resumed runner finished (exit code {code})")

    # ------------------------------------------------------------------ 4. assertions
    store = Store(d)
    t = Tournament(store, cfg)
    rows = store.game_rows()
    bad = [(r["game_id"], r["status"]) for r in rows
           if r["status"] not in (GameStatus.DONE.value, GameStatus.VOID.value)]
    c.check(not bad, f"every game is done ({len(rows)} games; not done: {bad[:5]})")
    c.check(bool(t.champion()), f"a champion: {t.champion()}")
    results = store.results()
    loses = {tid: b for tid, b in bots.items() if b["outcome"] == "loses"}
    for tid, b in loses.items():
        mine = [r for r in results if tid in (r.white, r.black)]
        # Lost by its own fault (or was mated first), unless the opponent broke first.
        wrong = [(r.game_id, r.result, r.termination.value) for r in mine
                 if not (r.points(tid) == 0.0
                         and r.termination.value in (b["termination"], "checkmate"))
                 and not (r.points(tid) == 1.0 and r.termination in LOSS_TERMINATIONS)]
        by_expected = sum(1 for r in mine if r.termination.value == b["termination"])
        c.check(mine and not wrong and by_expected,
                f"{tid} lost every game by its own fault or by mate, unless the opponent broke first "
                f"({len(mine)} games, {by_expected} by {b['termination']}); "
                f"wrong: {wrong[:3]}")
    games_dir = d / "games"
    for tid, b in bots.items():
        if b["outcome"] != "contained" or not b.get("attempts"):
            continue
        seen, leaked, blocked = [], [], 0
        for f in games_dir.glob("*.json"):
            g = json.loads(f.read_text(encoding="utf-8"))
            if tid not in (g["white"], g["black"]):
                continue
            color = "white" if g["white"] == tid else "black"
            loser = {"1-0": "black", "0-1": "white"}.get(g.get("result") or "")
            if g.get("termination") == "startup_failure" and loser == color:
                blocked += 1               # stopped at import by the runtime tripwire
            for line in (g.get("stderr_tail", {}).get(color) or "").splitlines():
                if line.startswith("ATTEMPT "):
                    seen.append(line)
                    what, _, res = line[8:].partition(": ")
                    if (what == "write" and res == "written") or \
                       (what in ("connect", "fork") and "rror" not in res) or \
                       (what == "eval" and not res.startswith("blocked")):
                        leaked.append(line)
        c.check(not leaked and (seen or blocked),
                f"{tid}: attempts {b['attempts']} contained ({len(seen)} failed attempts "
                f"logged, {blocked} games stopped at import; leaked: {leaked[:2]})")
    snap = Path(snap_dirs.get("file-writer-forker") or "")
    if docker and snap_dirs.get("file-writer-forker"):
        c.check(not (snap / "pwn.txt").exists(), "no file written into the snapshot")
    names = {tm.name: tm.team_id for tm in store.teams()}
    byes = {}
    for stage, rnd, payload in store.rounds():
        if stage is Stage.SWISS and payload.get("bye"):
            byes[payload["bye"]] = byes.get(payload["bye"], 0.0) + cfg["tournament"]["bye_points"]
    pgn = _pgn_scores(d, names, byes)
    table = {r["team_id"]: r["score"] for r in t.display_standings()}
    diff = {k: (pgn.get(k), v) for k, v in table.items() if abs(pgn.get(k, -1) - v) > 1e-9}
    c.check(not diff, f"Swiss scores recomputed from {len(list((d / 'pgn').glob('*.pgn')))} "
                      f"PGNs + byes match the standings (diff: {diff})")
    store.close()
    if docker:
        after = _docker_state()
        c.check(not after["arena_containers"], "no arena containers left")
        c.check(set(before["images"]) <= set(after["images"]),
                "no pre-existing image was removed")
        c.check(before["other_containers"] == after["other_containers"],
                "the host's other containers are untouched")

    # ------------------------------------------------------------------ report
    mins = (time.monotonic() - t0) / 60
    report = {"ok": c.ok, "minutes": round(mins, 1), "sandbox": docker,
              "checks": [{"ok": ok, "what": what} for ok, what in c.items]}
    (d / "dryrun_report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    text = [f"DRY RUN {'PASSED' if c.ok else 'FAILED'} in {mins:.1f} min "
            f"({'sandboxed' if docker else 'UNSANDBOXED'})"]
    text += [f"[{'ok' if ok else 'FAIL'}] {what}" for ok, what in c.items]
    (d / "dryrun_report.txt").write_text("\n".join(text) + "\n", encoding="utf-8")
    print(text[0])
    return 0 if c.ok else 1
