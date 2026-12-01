"""Scheduler with the real sandbox (T10b). Run in WSL: pytest -m docker."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from arena.models import GameStatus
from arena.scheduler import DockerFactory, Scheduler
from arena.store import Store
from arena.tournament import Tournament

pytestmark = [pytest.mark.docker,
              pytest.mark.skipif(sys.platform == "win32", reason="the event topology is Linux")]

BOTS = Path(__file__).resolve().parents[1] / "dummy_bots"
TEAMS = [("ga", "greedy_a"), ("gb", "greedy_b"), ("ra", "random_a"), ("rb", "random_b")]


def _containers(run_id: str) -> list[str]:
    out = subprocess.run(["docker", "ps", "-a", "-q", "--filter", "label=arena.managed=1",
                          "--filter", f"label=arena.run={run_id}"],
                         capture_output=True, text=True, timeout=30, check=True)
    return out.stdout.split()


@pytest.fixture(scope="module")
def image():
    from arena.sandbox.build import ensure_image
    return ensure_image(allow_build=False)


def test_four_team_tournament_on_two_slots_with_real_containers(tmp_path, image):
    snaps = tmp_path / "snapshots"
    for tid, bot in TEAMS:
        dest = snaps / tid
        shutil.copytree(BOTS / bot, dest)
        for p in [snaps, dest, *dest.rglob("*")]:
            os.chmod(p, 0o755 if p.is_dir() else 0o644)
    cfg = {"tournament": {"name": "Docker Cup", "seed": 3, "swiss_rounds": 1,
                          "knockout_size": 2},
           "time": {"base": 30.0, "increment": 0.5, "ply_cap": 20, "pace": 0.05,
                    "ping_count": 3},
           "run": {"parallel": 2, "max_retries": 2}}
    store = Store(tmp_path / "results")
    t = Tournament(store, cfg)
    t.register([(tid, f"Team {tid}") for tid, _ in TEAMS])
    for tid, _ in TEAMS:
        store.set_snapshot(tid, str(snaps / tid))
    events = []
    sched = Scheduler(store, t, cfg, transport_factory=DockerFactory(image),
                      event_sink=lambda e, d: events.append((e, d)), poll=0.05)
    th = threading.Thread(target=sched.run, daemon=True)
    th.start()
    th.join(600)
    if th.is_alive():
        sched.stop()
        th.join(60)
        pytest.fail("tournament did not finish")
    try:
        assert t.phase() == "done" and t.champion() in {tid for tid, _ in TEAMS}
        assert all(st is GameStatus.DONE for _, st in store.games())
        ids = [r.game_id for r in store.results()]
        assert len(ids) == len(set(ids)) >= 8
        assert {cpu for _, cpu, _, _ in sched.start_log} == {1, 2}
        assert max(n for _, _, _, n in sched.start_log) <= 2
        # every game was really played in the sandbox, by both bots
        assert all(r.termination.value != "aborted" for r in store.results())
        assert {e for e, _ in events} >= {"game_start", "move", "game_end", "standings",
                                          "bracket"}
    finally:
        assert _containers(sched.run_id) == []
