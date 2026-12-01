"""Mini timing check (T07b): N parallel sandboxed games, referee-vs-bot overhead and CPU spread.

    python -m arena.bench_timing --levels 1,4 [--games-per-slot 2] [--plies 100] [--out FILE]

Run in WSL (the event topology). For each level N it plays N games at a time, one OS process
per game, each game's two containers pinned to its own slot CPU (1..N), with both sides the
timer bot (fixed work per move, reporting its own get_move time on stderr). Per move:

  overhead = referee elapsed (t_recv - t_send) - bot's own get_move time
  excess   = charged - bot's own get_move time   (what the clock took beyond the bot's work)

and per slot the median time of the fixed work (the CPU-speed spread).

T15: `python -m arena bench-timing --levels 4,3,2` runs the study and `python -m arena
timing-report [--bench FILE] [--md OUT]` summarises it (recommended N) together with the latest
tournament's per-move timings from <results>/games/*.json.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import statistics
import sys
import tempfile
import time
import uuid
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import arena  # noqa: F401  (puts starter_kit/ on sys.path)
from arena.sandbox.build import ensure_image
from arena.sandbox.docker_transport import DockerTransport, sweep
from harness.game import GameConfig, play_game

BOT_DIR = Path(__file__).resolve().parent / "bench_bots" / "timer"


def _snapshot() -> str:
    root = Path(tempfile.mkdtemp(prefix="arena-bench-"))
    dest = root / "timer"
    shutil.copytree(BOT_DIR, dest, ignore=shutil.ignore_patterns("__pycache__"))
    for p in [root, dest, *dest.rglob("*")]:
        os.chmod(p, 0o755 if p.is_dir() else 0o644)
    return str(dest)


def _bot_times(stderr_tail: str) -> dict[int, tuple[float, float]]:
    out = {}
    for line in stderr_tail.splitlines():
        parts = line.split()
        if len(parts) == 4 and parts[0] == "BENCH":
            out[int(parts[1])] = (float(parts[2]), float(parts[3]))
    return out


def play_one(args: tuple) -> dict:
    """One sandboxed game on `cpu` (runs in its own process). Returns per-move samples."""
    snapshot, cpu, run_id, gid, image, plies, pace = args
    w = DockerTransport(snapshot, cpu, run_id, gid, "white", image)
    b = DockerTransport(snapshot, cpu, run_id, gid, "black", image)
    cfg = GameConfig(ply_cap=plies, pace=pace, white_base=120.0, black_base=120.0)
    t0 = time.monotonic()
    out = play_game(w, b, cfg)
    wall = time.monotonic() - t0
    bot = {c: _bot_times(out.exit_info[c].stderr_tail if out.exit_info.get(c) else "")
           for c in ("white", "black")}
    samples = []
    for rec in out.records:
        # move_stack length when the bot was asked = ply - 1
        got = bot[rec.color].get(rec.ply - 1)
        if got is None:
            continue
        get_move_s, work_s = got
        samples.append({"cpu": cpu, "color": rec.color, "ply": rec.ply,
                        "raw": rec.raw_elapsed, "charged": rec.charged,
                        "get_move": get_move_s, "work": work_s})
    return {"cpu": cpu, "game": gid, "result": out.result, "termination": out.termination,
            "plies": out.plies, "wall": wall, "allowance": out.allowance,
            "ping_rtts": out.ping_rtts,
            "removed": [w.removed, b.removed], "samples": samples}


def _q(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, max(0, round(q * (len(xs) - 1))))]


def _dist_ms(xs: list[float]) -> dict:
    if not xs:
        return {"n": 0}
    return {"n": len(xs), "median": statistics.median(xs) * 1e3, "p95": _q(xs, 0.95) * 1e3,
            "p99": _q(xs, 0.99) * 1e3, "max": max(xs) * 1e3, "min": min(xs) * 1e3}


def run_level(n: int, games_per_slot: int, plies: int, pace: float, image: str,
              snapshot: str) -> dict:
    run_id = "bench" + uuid.uuid4().hex[:6]
    jobs = [(snapshot, cpu, run_id, f"L{n}-c{cpu}-g{g}", image, plies, pace)
            for g in range(games_per_slot) for cpu in range(1, n + 1)]
    games = []
    try:
        with ProcessPoolExecutor(max_workers=n) as pool:
            games = list(pool.map(play_one, jobs))
    finally:
        sweep(run_id)
    samples = [s for g in games for s in g["samples"]]
    overhead = [s["raw"] - s["get_move"] for s in samples]
    excess = [s["charged"] - s["get_move"] for s in samples]
    per_cpu = {}
    for cpu in range(1, n + 1):
        mine = [s for s in samples if s["cpu"] == cpu]
        per_cpu[cpu] = {"overhead_median_ms": statistics.median(
                            [s["raw"] - s["get_move"] for s in mine]) * 1e3 if mine else None,
                        "work_median_ms": statistics.median(
                            [s["work"] for s in mine]) * 1e3 if mine else None}
    works = [v["work_median_ms"] for v in per_cpu.values() if v["work_median_ms"]]
    allow = [a for g in games for a in g["allowance"].values()]
    pings = [r for g in games for rs in g["ping_rtts"].values() for r in rs]
    return {
        "level": n, "games": len(games), "moves": len(samples),
        "terminations": sorted({g["termination"] for g in games}),
        "all_removed": all(all(g["removed"]) for g in games),
        "overhead_ms": _dist_ms(overhead), "excess_ms": _dist_ms(excess),
        "allowance_ms": _dist_ms(allow), "ping_rtt_ms": _dist_ms(pings),
        "per_cpu": per_cpu,
        "work_spread": {"max_over_min": max(works) / min(works) if works else None,
                        "cv": statistics.pstdev(works) / statistics.mean(works)
                        if len(works) > 1 else 0.0},
        "games_detail": [{k: v for k, v in g.items() if k != "samples"} for g in games],
    }


def _fmt(d: dict) -> str:
    if not d.get("n"):
        return "n=0"
    return (f"n={d['n']} median {d['median']:.2f} p95 {d['p95']:.2f} p99 {d['p99']:.2f} "
            f"max {d['max']:.2f} min {d['min']:.2f}")


# ----------------------------------------------------------------------------- T15 report

P99_TARGET_MS = 20.0       # PLAN M10: referee overcharge p99 at the chosen level
SPREAD_LIMIT = 1.25        # max/min median work across slots


def recommend(report: dict) -> tuple[int | None, list[str]]:
    """Highest measured level whose overcharge p99 < 20 ms, every container was removed, and
    the slot spread stays <= 1.25x. Returns (level or None, reasons per level)."""
    best, why = None, []
    for lvl in report.get("levels", []):
        n, ex, ws = lvl["level"], lvl["excess_ms"], lvl["work_spread"]
        problems = []
        if not ex.get("n"):
            problems.append("no samples")
        elif ex["p99"] >= P99_TARGET_MS:
            problems.append(f"overcharge p99 {ex['p99']:.1f} ms >= {P99_TARGET_MS:g}")
        if (ws.get("max_over_min") or 1.0) > SPREAD_LIMIT:
            problems.append(f"slot spread {ws['max_over_min']:.2f}x > {SPREAD_LIMIT}x")
        if not lvl.get("all_removed", True):
            problems.append("containers not removed")
        why.append(f"N={n}: " + ("ok" if not problems else "; ".join(problems)))
        if not problems and (best is None or n > best):
            best = n
    return best, why


def games_summary(results_dir: str | Path) -> dict:
    """Per-move timing of a real tournament from <results>/games/*.json."""
    files = sorted(p for p in Path(results_dir, "games").glob("*.json") if p.stem.count(".") == 0)
    charged, rtts, allow, margins, flags = [], [], [], [], []
    per_cpu: dict[int, list[float]] = {}
    for f in files:
        g = json.loads(f.read_text(encoding="utf-8"))
        for r in g.get("records", []):
            charged.append(r["charged"])
            margins.append(r["time_left_after"])
            per_cpu.setdefault(g.get("cpu", 0), []).append(r["charged"])
        rtts += [x for xs in g.get("ping_rtts", {}).values() for x in xs]
        allow += list(g.get("allowance", {}).values())
        if g.get("termination") == "time_forfeit":
            flags.append({"game": g["game_id"], "detail": g.get("detail", "")[:200]})
    return {"games": len(files), "moves": len(charged), "charged_ms": _dist_ms(charged),
            "ping_rtt_ms": _dist_ms(rtts), "allowance_ms": _dist_ms(allow),
            "close_calls": sum(1 for m in margins if m < 0.2), "flags": flags,
            "per_cpu_median_charged_ms": {c: statistics.median(v) * 1e3
                                          for c, v in sorted(per_cpu.items()) if v}}


def report_markdown(bench: dict | None, games: dict | None) -> str:
    out = ["# Timing report", ""]
    if bench:
        n, why = recommend(bench)
        out += [f"Benchmark: {bench.get('when', '?')} on `{bench.get('host', '?')}`; pace "
                f"{bench.get('pace')} s, {bench.get('plies')} plies, timer bot (fixed work).", "",
                "| N | moves | overhead ms median / p95 / p99 / max | overcharge ms median / p95 "
                "/ p99 / max | ping RTT ms median / p99 | slot work max/min | CV |",
                "|---|---|---|---|---|---|---|"]
        for lvl in bench.get("levels", []):
            o, e, r, ws = lvl["overhead_ms"], lvl["excess_ms"], lvl["ping_rtt_ms"],                 lvl["work_spread"]
            q = lambda d, k: f"{d[k]:.2f}" if d.get("n") else "-"  # noqa: E731
            out.append(f"| {lvl['level']} | {lvl['moves']} | {q(o, 'median')} / {q(o, 'p95')} / "
                       f"{q(o, 'p99')} / {q(o, 'max')} | {q(e, 'median')} / {q(e, 'p95')} / "
                       f"{q(e, 'p99')} / {q(e, 'max')} | {q(r, 'median')} / {q(r, 'p99')} | "
                       f"{(ws.get('max_over_min') or 0):.3f} | {ws.get('cv', 0):.3f} |")
        out += ["", f"**Recommended parallelism: N={n}**" if n else
                "**No measured level met the targets.**",
                f"(targets: overcharge p99 < {P99_TARGET_MS:g} ms, slot spread <= "
                f"{SPREAD_LIMIT}x, every container removed)", ""]
        out += [f"- {w}" for w in why] + [""]
    if games:
        c, r, a = games["charged_ms"], games["ping_rtt_ms"], games["allowance_ms"]
        out += ["## Latest tournament", "",
                f"{games['games']} games, {games['moves']} bot moves. Charged per move ms: "
                + (f"median {c['median']:.1f}, p99 {c['p99']:.1f}, max {c['max']:.1f}"
                   if c.get("n") else "n/a") + ".",
                "Calibration ping RTT ms: " + (f"median {r['median']:.2f}, p99 {r['p99']:.2f}"
                                               if r.get("n") else "n/a")
                + "; allowance ms: " + (f"median {a['median']:.2f}, max {a['max']:.2f}"
                                       if a.get("n") else "n/a") + ".",
                f"Moves leaving < 0.2 s on the clock: {games['close_calls']}. "
                f"Time forfeits: {len(games['flags'])}.", ""]
        for f in games["flags"]:
            out.append(f"- {f['game']}: {f['detail']}")
    return "\n".join(out).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m arena.bench_timing", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--levels", default="1,4")
    ap.add_argument("--games-per-slot", type=int, default=2)
    ap.add_argument("--plies", type=int, default=100)
    ap.add_argument("--pace", type=float, default=0.25)
    ap.add_argument("--out", default="results/bench/t07b.json")
    args = ap.parse_args(argv)
    if sys.platform == "win32":
        print("run this in WSL (the event topology)", file=sys.stderr)
        return 2
    image = ensure_image(allow_build=False)
    snapshot = _snapshot()
    report = {"when": time.strftime("%Y-%m-%d %H:%M:%S"), "host": platform.platform(),
              "pace": args.pace, "plies": args.plies, "levels": []}
    try:
        for n in (int(x) for x in args.levels.split(",")):
            lvl = run_level(n, args.games_per_slot, args.plies, args.pace, image, snapshot)
            report["levels"].append(lvl)
            print(f"N={n}: {lvl['games']} games, {lvl['moves']} moves, "
                  f"terminations {lvl['terminations']}, removed {lvl['all_removed']}")
            print(f"  overhead (elapsed - get_move) ms: {_fmt(lvl['overhead_ms'])}")
            print(f"  excess (charged - get_move) ms:   {_fmt(lvl['excess_ms'])}")
            print(f"  allowance ms:                     {_fmt(lvl['allowance_ms'])}")
            print(f"  calibration ping RTT ms:          {_fmt(lvl['ping_rtt_ms'])}")
            for cpu, v in lvl["per_cpu"].items():
                print(f"  cpu {cpu}: overhead median {v['overhead_median_ms']:.2f} ms, "
                      f"work median {v['work_median_ms']:.2f} ms")
            ws = lvl["work_spread"]
            print(f"  work spread max/min {ws['max_over_min']:.3f}, CV {ws['cv']:.3f}")
    finally:
        shutil.rmtree(Path(snapshot).parent, ignore_errors=True)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
