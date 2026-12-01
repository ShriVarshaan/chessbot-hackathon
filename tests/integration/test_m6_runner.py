"""M6 verification (PLAN §3): a 15-bot tournament, a hard runner kill mid-round 2, restart.

No Docker: bots run as plain subprocesses through the CLI's hidden --unsafe-no-sandbox
transport. The 15 bots are deterministic (stable CRC32 tie-breaks, no randomness, no clock
use), so an interrupted-and-resumed run must give exactly the same games as an uninterrupted
run with the same seed.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from arena.cli import main
from arena.config import load_config
from arena.models import GameStatus, Stage
from arena.store import Store
from arena.tournament import Tournament

ROOT = Path(__file__).resolve().parents[2]
N_TEAMS = 15

BOT = '''"""Deterministic test bot {i}: {style}, ties broken by a stable hash."""
import zlib

import chess

SEED = {i}
GREEDY = {greedy}
VALUES = {{chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5,
          chess.QUEEN: 9, chess.KING: 0}}


def get_move(board, time_left, increment):
    fen = board.fen()

    def score(move):
        gain = 0
        if GREEDY and board.is_capture(move):
            victim = board.piece_type_at(move.to_square) or chess.PAWN
            gain = VALUES[victim]
        return (gain, zlib.crc32(f"{{SEED}}:{{fen}}:{{move.uci()}}".encode()))

    return max(board.legal_moves, key=score)
'''

CONFIG = """
[tournament]
name = "M6 Cup"
seed = 20261201
swiss_rounds = 4
knockout_size = 8

[time]
ply_cap = 30
pace = 0.0
ping_count = 2

[run]
parallel = 4
"""


def make_event(base: Path) -> tuple[list[str], Path]:
    bots = base / "bots"
    for i in range(N_TEAMS):
        d = bots / f"t{i:02d}"
        d.mkdir(parents=True)
        greedy = i % 3 != 0
        (d / "bot.py").write_text(BOT.format(i=i, greedy=greedy,
                                             style="greedy" if greedy else "hash-only"),
                                  encoding="utf-8")
    cfg_path = base / "arena.toml"
    cfg_path.write_text(CONFIG, encoding="utf-8")
    results = base / "results"
    store = Store(results)
    t = Tournament(store, load_config(cfg_path))
    t.register([(f"t{i:02d}", f"Team {i:02d}") for i in range(N_TEAMS)])
    for i in range(N_TEAMS):
        store.set_snapshot(f"t{i:02d}", str(bots / f"t{i:02d}"))
    store.close()
    return ["--config", str(cfg_path), "--results", str(results)], results


def games_by_id(results: Path) -> dict:
    store = Store(results)
    try:
        return {r.game_id: (r.white, r.black, r.result, r.termination.value, r.plies)
                for r in store.results()}
    finally:
        store.close()


def final_tables(results: Path, cfg_path: str) -> tuple[list, str | None]:
    store = Store(results)
    try:
        t = Tournament(store, load_config(cfg_path))
        rows = [(r["rank"], r["team_id"], r["score"], r["buchholz"], r["sonneborn_berger"],
                 r["wins"]) for r in t.display_standings()]
        return rows, t.champion()
    finally:
        store.close()


def events(results: Path, *kinds: str) -> list[tuple[str, dict]]:
    store = Store(results)
    try:
        marks = ",".join("?" * len(kinds))
        return [(k, json.loads(d)) for k, d in store._read(
            f"SELECT kind, data FROM events WHERE kind IN ({marks}) ORDER BY id", kinds)]
    finally:
        store.close()


def start_cli(base_args: list[str]) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-m", "arena", *base_args, "start", "--no-display",
                             "--unsafe-no-sandbox"], cwd=str(ROOT),
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def wait_until(cond, timeout: float, proc: subprocess.Popen | None = None) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return
        if proc is not None and proc.poll() is not None:
            raise AssertionError(f"runner exited early:\n{proc.stdout.read()[-3000:]}")
        time.sleep(0.1)
    raise AssertionError("condition not reached in time")


@pytest.mark.slow
def test_m6_kill_and_resume_matches_an_uninterrupted_run(tmp_path, capsys):
    # A: uninterrupted, in-process
    args_a, res_a = make_event(tmp_path / "a")
    assert main(args_a + ["start", "--no-display", "--unsafe-no-sandbox"]) == 0
    capsys.readouterr()
    games_a = games_by_id(res_a)
    table_a, champ_a = final_tables(res_a, args_a[1])
    assert champ_a is not None
    swiss = [g for g in games_a if g.startswith("S") and g[1].isdigit()]
    assert len(swiss) == 56                          # 4 rounds x 7 boards x 2 games

    # B: same seed; hard-kill the runner process once round 2 has results, then restart
    args_b, res_b = make_event(tmp_path / "b")
    proc = start_cli(args_b)
    try:
        wait_until(lambda: any(g.startswith("S2-") for g in games_by_id(res_b)), 300, proc)
        proc.kill()                                  # no cleanup, no graceful shutdown
        proc.wait(30)
    finally:
        if proc.poll() is None:
            proc.kill()
    store = Store(res_b)
    running = [s.game_id for s, st in store.games(GameStatus.RUNNING)]
    killed_at = len(store.results())
    store.close()
    assert killed_at < len(games_a)

    proc = start_cli(args_b)
    try:
        # live parallelism changes while the resumed run plays: 4 -> 2 -> 6
        wait_until(lambda: len(games_by_id(res_b)) >= killed_at + 4, 300, proc)
        assert main(args_b + ["set-parallel", "2", "--wait", "10"]) == 0
        n2 = len(games_by_id(res_b))
        wait_until(lambda: len(games_by_id(res_b)) >= n2 + 6, 300, proc)
        assert main(args_b + ["set-parallel", "6", "--wait", "10"]) == 0
        out, _ = proc.communicate(timeout=600)
    finally:
        if proc.poll() is None:
            proc.kill()
    assert proc.returncode == 0, out[-3000:]
    assert "champion:" in out

    # no lost or duplicate games, and exactly the uninterrupted run's games and standings
    store = Store(res_b)
    ids = [r.game_id for r in store.results()]
    assert len(ids) == len(set(ids))
    assert all(st is GameStatus.DONE for _, st in store.games())
    assert len(store.games(stage=Stage.SWISS)) == 56
    store.close()
    assert games_by_id(res_b) == games_a
    assert final_tables(res_b, args_b[1]) == (table_a, champ_a)
    assert set(running) <= set(ids)                  # games killed mid-play were replayed

    # never more games than N at a start, N went 4 -> 2 -> 6, and no CPU double-booked
    busy: dict[int, str] = {}
    seen_parallel = []
    for kind, d in events(res_b, "runner_start", "game_started", "slot_released"):
        if kind == "runner_start":
            busy.clear()                             # a new runner process: all slots free
        elif kind == "game_started":
            assert d["running"] <= d["parallel"], d
            assert d["cpu"] not in busy, (d, busy)
            assert 1 <= d["cpu"] <= d["parallel"], d
            busy[d["cpu"]] = d["game_id"]
            if not seen_parallel or seen_parallel[-1] != d["parallel"]:
                seen_parallel.append(d["parallel"])
        else:
            busy.pop(d["cpu"], None)
    assert seen_parallel[-3:] == [4, 2, 6] or seen_parallel[-2:] == [2, 6], seen_parallel
    assert 2 in seen_parallel and seen_parallel[-1] == 6


@pytest.mark.slow
@pytest.mark.skipif(sys.platform == "win32", reason="checks POSIX pids")
def test_workers_stop_soon_after_the_runner_is_hard_killed(tmp_path):
    import os
    args, results = make_event(tmp_path)
    proc = start_cli(args)
    try:
        wait_until(lambda: len(events(results, "game_started")) >= 2, 120, proc)
        pids = [d["worker_pid"] for _, d in events(results, "game_started")]
        proc.kill()
        proc.wait(30)
    finally:
        if proc.poll() is None:
            proc.kill()

    def alive(pid):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        try:   # a zombie of the dead runner counts as gone
            with open(f"/proc/{pid}/stat") as f:
                return f.read().split(") ")[-1][:1] != "Z"
        except OSError:
            return False

    wait_until(lambda: not any(alive(p) for p in pids), 15)
