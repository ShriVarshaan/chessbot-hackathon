"""Game worker: plays ONE game in its own OS process and reports over a multiprocessing queue.

The scheduler (main process) starts one of these per game with the `spawn` start method, so
it behaves the same on Windows and Linux. A worker never touches the store (T10a single-writer
rule): it only puts messages on `out_q`, each a tuple tagged with the game's `token`, so the
main process can ignore anything from a worker it has already given up on.

    ("event",   token, {display event with "slot" and "game_id" added})
    ("outcome", token, {GameOutcome as a plain dict, plus "cleanup_ok"})

`cleanup_ok` is False when a transport could not confirm that its container is gone
(`DockerTransport.removed`); the scheduler then sweeps the game's containers by label before
it reuses the CPU. Transports without a `removed` attribute (plain subprocesses) count as clean.
"""
from __future__ import annotations

import dataclasses
import multiprocessing
import os
import signal
import threading
import time
import traceback

import arena  # noqa: F401  (puts starter_kit/ on sys.path)
from harness.game import ABORTED, GameConfig, play_game
from harness.transport import InfraError

COLORS = ("white", "black")


@dataclasses.dataclass(frozen=True)
class WorkerJob:
    """Everything one worker needs; must pickle (spawn)."""
    token: str
    game_id: str
    slot: int
    cpu: int
    run_id: str
    snapshots: dict           # color -> snapshot dir
    game_cfg: dict            # GameConfig(**game_cfg)
    factory: object           # transport_factory(snapshot_dir, cpu, run_id, game_id, color)


def outcome_dict(outcome, cleanup_ok: bool) -> dict:
    return {
        "result": outcome.result, "termination": outcome.termination, "detail": outcome.detail,
        "moves": list(outcome.moves), "plies": outcome.plies,
        "records": [dataclasses.asdict(r) for r in outcome.records],
        "allowance": dict(outcome.allowance), "clocks": dict(outcome.clocks),
        "ping_rtts": {c: list(v) for c, v in outcome.ping_rtts.items()},
        "exit_info": {c: (dataclasses.asdict(i) if i is not None else None)
                      for c, i in outcome.exit_info.items()},
        "pgn": outcome.pgn, "cleanup_ok": cleanup_ok,
    }


def _aborted(detail: str, cleanup_ok: bool) -> dict:
    return {"result": None, "termination": ABORTED, "detail": detail[:2000], "moves": [],
            "plies": 0, "records": [], "allowance": {}, "clocks": {}, "ping_rtts": {},
            "exit_info": {}, "pgn": "", "cleanup_ok": cleanup_ok}


PARENT_POLL = 0.5


def _watch_parent(transports: dict, done: threading.Event) -> None:
    """If the runner dies (kill -9, crash), stop this game at once instead of playing on
    unobserved: kill both bots (`docker kill` by verified ID) and exit. The next runner start
    sweeps whatever containers remain."""
    parent = multiprocessing.parent_process()
    if parent is None:
        return
    while not done.wait(PARENT_POLL):
        if not parent.is_alive():
            for t in list(transports.values()):
                try:
                    t.kill()
                except Exception:
                    pass
            time.sleep(PARENT_POLL)            # let the fire-and-forget `docker kill`s spawn
            os._exit(3)


def run_worker(job: WorkerJob, out_q) -> None:
    """Process entry point. Always ends by putting exactly one outcome (unless killed)."""
    # Ctrl+C in the terminal reaches the whole process group: the runner decides what stops.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    transports = {}
    done = threading.Event()
    threading.Thread(target=_watch_parent, args=(transports, done), daemon=True,
                     name="parent-watch").start()

    def on_event(event: dict) -> None:
        data = dict(event)
        etype = data.pop("type")
        data.update(slot=job.slot, game_id=job.game_id)
        out_q.put(("event", job.token, {"type": etype, **data}))

    def cleanup_ok() -> bool:
        return all(getattr(t, "removed", True) for t in transports.values())

    try:
        for color in COLORS:
            transports[color] = job.factory(job.snapshots[color], job.cpu, job.run_id,
                                            job.game_id, color)
        outcome = play_game(transports["white"], transports["black"],
                            GameConfig(**job.game_cfg), on_event=on_event)
        msg = outcome_dict(outcome, cleanup_ok())
    except InfraError as exc:          # e.g. the factory itself could not build a transport
        msg = _aborted(f"infrastructure error: {exc}", cleanup_ok())
    except BaseException:              # a referee-side bug: never scored (PLAN 2.3)
        msg = _aborted("referee exception: " + traceback.format_exc(limit=5), False)
    done.set()
    out_q.put(("outcome", job.token, msg))
