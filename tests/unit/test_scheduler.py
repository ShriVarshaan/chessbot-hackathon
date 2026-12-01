"""Scheduler (T10b) without Docker: workers run bots as plain subprocesses (runner.py)."""
from __future__ import annotations

import threading
import time
from collections import Counter
from pathlib import Path

import pytest

from arena.models import GameStatus, Stage, Termination
from arena.scheduler import ABORTED_DETAIL, Scheduler
from arena.store import Store
from arena.tournament import Tournament
from harness.transport import InfraError, SubprocessTransport, runner_command

BOTS = Path(__file__).resolve().parents[1] / "dummy_bots"
TEAMS = [("ga", "greedy_a"), ("gb", "greedy_b"), ("ra", "random_a"), ("rb", "random_b"),
         ("gc", "greedy_a"), ("gd", "greedy_b"), ("rc", "random_a"), ("rd", "random_b")]


class SubFactory:
    """Picklable transport factory: the bot as a plain runner.py subprocess."""

    def __call__(self, snapshot_dir, cpu, run_id, game_id, color):
        return SubprocessTransport(runner_command(snapshot_dir))


class FailingFactory(SubFactory):
    """InfraError for every attempt at one game; normal for the rest."""

    def __init__(self, game_id):
        self.game_id = game_id

    def __call__(self, snapshot_dir, cpu, run_id, game_id, color):
        if game_id == self.game_id:
            raise InfraError("injected infrastructure fault")
        return super().__call__(snapshot_dir, cpu, run_id, game_id, color)


def make_cfg(rounds=2, ko=4, parallel=3, ply_cap=16, pace=0.0, retries=2):
    return {"tournament": {"name": "Test Cup", "seed": 11, "swiss_rounds": rounds,
                           "knockout_size": ko},
            "time": {"base": 30.0, "increment": 0.5, "ply_cap": ply_cap, "pace": pace,
                     "ping_count": 2, "startup_timeout": 20.0},
            "run": {"parallel": parallel, "max_retries": retries}}


def setup(tmp_path, cfg, teams=TEAMS):
    store = Store(tmp_path / "results")
    t = Tournament(store, cfg)
    t.register([(tid, f"Team {tid.upper()}") for tid, _ in teams])
    for tid, bot in teams:
        store.set_snapshot(tid, str(BOTS / bot))
    return store, t


class Sink:
    def __init__(self):
        self.events: list[tuple[str, dict]] = []
        self.lock = threading.Lock()

    def __call__(self, etype, data):
        with self.lock:
            self.events.append((etype, data))

    def of(self, etype):
        with self.lock:
            return [d for e, d in self.events if e == etype]


def make_sched(store, t, cfg, factory=None, sink=None):
    return Scheduler(store, t, cfg, transport_factory=factory or SubFactory(),
                     event_sink=sink, ncpu=10, sweeper=lambda run_id, game_id=None: [],
                     poll=0.05, settle=0.0)


def run_in_thread(sched):
    th = threading.Thread(target=sched.run, daemon=True)
    th.start()
    return th


def wait_for(cond, timeout=180.0, every=0.05, tick=None):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if tick is not None:
            tick()
        if cond():
            return True
        time.sleep(every)
    raise AssertionError("condition not reached in time")


def finish(sched, th, timeout=240.0):
    th.join(timeout)
    if th.is_alive():
        sched.stop()
        th.join(30)
        raise AssertionError("scheduler did not finish")


def assert_recorded_once(store):
    results = store.results()
    ids = [r.game_id for r in results]
    assert len(ids) == len(set(ids)), [g for g, n in Counter(ids).items() if n > 1]
    done = {s.game_id for s, st in store.games() if st is GameStatus.DONE}
    assert set(ids) == done
    assert not [s.game_id for s, st in store.games() if st is GameStatus.RUNNING]


def slot_occupancy_ok(sink):
    """Replay game_start/game_end: never two games on one slot at the same time."""
    busy = {}
    for etype, d in list(sink.events):
        if etype == "game_start":
            assert d["slot"] not in busy, (d, busy)
            busy[d["slot"]] = d["game_id"]
        elif etype == "game_end" and busy.get(d["slot"]) == d["game_id"]:
            del busy[d["slot"]]


# --------------------------------------------------------------------------- 1. full run

@pytest.mark.slow
def test_full_tournament_runs_to_a_champion(tmp_path):
    cfg = make_cfg()
    store, t = setup(tmp_path, cfg)
    sink = Sink()
    sched = make_sched(store, t, cfg, sink=sink)
    finish(sched, run_in_thread(sched))
    assert t.phase() == "done" and t.champion() in {tid for tid, _ in TEAMS}
    assert_recorded_once(store)
    assert len(store.games(GameStatus.DONE, stage=Stage.SWISS)) == 16
    types = {e for e, _ in sink.events}
    assert {"layout", "status", "game_start", "turn", "move", "game_end", "standings",
            "bracket"} <= types
    assert all(st is GameStatus.DONE for _, st in store.games())
    # every recorded game has its files, and only the main process wrote them
    for r in store.results():
        assert (store.dir / "pgn" / f"{r.game_id}.pgn").exists()
        assert (store.dir / "games" / f"{r.game_id}.json").exists()
    assert max(n for _, _, _, n in sched.start_log) <= 3
    assert {cpu for _, cpu, _, _ in sched.start_log} <= {1, 2, 3}
    slot_occupancy_ok(sink)
    assert sink.of("status")[-1]["phase"] == "done"
    snap = sched.snapshot()
    assert snap["title"] == "Test Cup" and snap["layout"] == {"parallel": 3}
    assert snap["slots"] == [None, None, None] and snap["bracket"]["matches"]
    assert {row["name"] for row in snap["standings"]} >= {"Team GA", "Team RD"}


def test_game_start_event_and_slot_state(tmp_path):
    cfg = make_cfg(rounds=1, ko=2, parallel=1, ply_cap=60, pace=0.05)
    store, t = setup(tmp_path, cfg, TEAMS[:2])
    sink = Sink()
    sched = make_sched(store, t, cfg, sink=sink)
    sched.startup()
    wait_for(lambda: sink.of("move"), tick=sched.tick)
    gs = sink.of("game_start")[0]
    spec = store.game(gs["game_id"])
    assert gs["slot"] == 0 and gs["stage"] == "swiss" and gs["round"] == 1
    assert gs["white"] == {"id": spec.white, "name": f"Team {spec.white.upper()}"}
    assert len(gs["moves"]) == len(spec_book(spec)) and gs["armageddon"] is False
    assert gs["clocks"] == {"white": 30.0, "black": 30.0}
    state = sched.snapshot()["slots"][0]
    assert state["game_id"] == gs["game_id"] and len(state["moves"]) > len(gs["moves"])
    mv = sink.of("move")[0]
    assert mv["slot"] == 0 and mv["game_id"] == gs["game_id"] and "type" not in mv
    sched.shutdown()


def spec_book(spec):
    from harness.openings import opening_moves
    return opening_moves(spec.opening_index)


# --------------------------------------------------------------------------- 2. resume

@pytest.mark.slow
def test_stop_mid_round_two_then_resume_completes_without_duplicates(tmp_path):
    cfg = make_cfg(ply_cap=24)
    store, t = setup(tmp_path, cfg)
    sched = make_sched(store, t, cfg)
    th = run_in_thread(sched)
    wait_for(lambda: any(r.game_id.startswith("S2") for r in store.results()))
    sched.stop()
    th.join(60)
    assert not th.is_alive()
    assert not [s for s, st in store.games() if st is GameStatus.RUNNING]
    before = {r.game_id for r in store.results()}
    store.close()

    # a fresh process would build everything again from the same results dir
    store2 = Store(tmp_path / "results")
    t2 = Tournament(store2, cfg)
    sched2 = make_sched(store2, t2, cfg)
    assert sched2.run_id == sched.run_id
    finish(sched2, run_in_thread(sched2))
    assert t2.phase() == "done" and t2.champion() is not None
    assert_recorded_once(store2)
    assert before <= {r.game_id for r in store2.results()}
    # Structure only: the random/greedy bots aren't deterministic, so standings may differ
    # from an uninterrupted run; what must hold is every game once and the same shape.
    assert len(store2.games(GameStatus.DONE, stage=Stage.SWISS)) == 16


# --------------------------------------------------------------------------- 3. parallel

@pytest.mark.slow
def test_set_parallel_live_never_exceeds_n_and_never_double_books(tmp_path):
    cfg = make_cfg(ply_cap=30)
    store, t = setup(tmp_path, cfg)
    sink = Sink()
    sched = make_sched(store, t, cfg, sink=sink)
    th = run_in_thread(sched)
    wait_for(lambda: len(sched.start_log) >= 3)
    store.enqueue_command("set_parallel", {"n": 1})
    wait_for(lambda: sched.parallel == 1)
    n_at_1 = len(sched.start_log)
    wait_for(lambda: len(sched.start_log) >= n_at_1 + 2)
    store.enqueue_command("set_parallel", {"n": 4})
    finish(sched, th)
    for gid, cpu, parallel, running in sched.start_log:
        assert running <= parallel, (gid, cpu, parallel, running)
        assert cpu <= parallel, (gid, cpu, parallel)     # slot i uses CPU 1 + i
    assert [p for _, _, p, _ in sched.start_log][-1] == 4
    assert any(p == 1 for _, _, p, _ in sched.start_log)
    assert [d["parallel"] for d in sink.of("layout")] == [3, 1, 4]
    assert store.get_control()["parallel"] == 4
    slot_occupancy_ok(sink)
    assert_recorded_once(store)


def test_set_parallel_rejects_out_of_range_and_clamps_to_the_machine(tmp_path):
    cfg = make_cfg()
    store, t = setup(tmp_path, cfg)
    sched = Scheduler(store, t, cfg, transport_factory=SubFactory(), ncpu=4,
                      sweeper=lambda run_id, game_id=None: [])
    assert sched.parallel == 3                       # 4 CPUs, one kept for the host
    store.enqueue_command("set_parallel", {"n": 9})
    store.enqueue_command("set_parallel", {"n": 2})
    sched._process_commands()
    assert sched.parallel == 2
    store.enqueue_command("set_parallel", {"n": 8})
    sched._process_commands()
    assert sched.parallel == 3 and "clamped" in sched.message


# --------------------------------------------------------------------------- 4. pause

@pytest.mark.slow
def test_pause_resume_and_pause_now(tmp_path):
    cfg = make_cfg(parallel=2, ply_cap=40, pace=0.02)
    store, t = setup(tmp_path, cfg)
    sink = Sink()
    sched = make_sched(store, t, cfg, sink=sink)
    sched.startup()
    wait_for(lambda: len(sched.running) == 2, tick=sched.tick)
    store.enqueue_command("pause", {})
    sched.tick()
    started = len(sched.start_log)
    wait_for(lambda: not sched.running, tick=sched.tick)        # running games finish
    for _ in range(5):
        sched.tick()
    assert len(sched.start_log) == started                      # nothing new started
    assert len(store.results()) == 2 and sink.of("status")[-1]["paused"] is True

    store.enqueue_command("resume", {})
    wait_for(lambda: len(sched.running) == 2, tick=sched.tick)
    running = sorted(sched.running)
    store.enqueue_command("pause_now", {})
    sched.tick()
    assert not sched.running
    status = {s.game_id: st for s, st in store.games()}
    assert all(status[g] is GameStatus.QUEUED for g in running)
    ends = {d["game_id"]: d for d in sink.of("game_end")}
    assert all(ends[g]["termination"] == "aborted" for g in running)

    # requeued without spending a retry
    retries = dict(store._read("SELECT game_id, retries FROM games"))
    assert all(retries[g] == 0 for g in running)
    sched.shutdown()


# --------------------------------------------------------------------------- 5. infra fault

def test_injected_infra_fault_retries_then_needs_admin_and_pauses(tmp_path):
    cfg = make_cfg(rounds=1, ko=2, parallel=2, retries=1)
    store, t = setup(tmp_path, cfg, TEAMS[:4])
    t.advance()
    target = store.games()[0][0].game_id
    sink = Sink()
    sched = make_sched(store, t, cfg, factory=FailingFactory(target), sink=sink)
    th = run_in_thread(sched)
    wait_for(lambda: dict((s.game_id, st) for s, st in store.games())[target]
             is GameStatus.NEEDS_ADMIN)
    wait_for(lambda: sink.of("status") and sink.of("status")[-1]["paused"])
    sched.stop()
    th.join(60)
    msg = sink.of("status")[-1]["message"]
    assert target in msg and "rerun" in msg
    aborted = [d for d in sink.of("game_end") if d["game_id"] == target]
    assert len(aborted) == 2
    assert all(d["termination"] == "aborted" and d["detail"] == ABORTED_DETAIL
               for d in aborted)
    assert target not in {r.game_id for r in store.results()}


# --------------------------------------------------------------------------- 6. worker crash

def test_killed_worker_is_aborted_and_requeued(tmp_path):
    cfg = make_cfg(rounds=1, ko=2, parallel=1, ply_cap=60, pace=0.05)
    store, t = setup(tmp_path, cfg, TEAMS[:2])
    sink = Sink()
    sched = make_sched(store, t, cfg, sink=sink)
    sched.startup()
    wait_for(lambda: sink.of("move"), tick=sched.tick)
    [(gid, r)] = list(sched.running.items())
    r.proc.kill()
    r.proc.join(10)
    wait_for(lambda: any(d["game_id"] == gid for d in sink.of("game_end")), tick=sched.tick)
    end = [d for d in sink.of("game_end") if d["game_id"] == gid][0]
    assert end["termination"] == "aborted" and end["result"] is None
    assert gid not in {x.game_id for x in store.results()}
    # requeued (and, with parallel 1 and nothing else pending, started again)
    assert dict((s.game_id, st) for s, st in store.games())[gid] in (
        GameStatus.QUEUED, GameStatus.RUNNING)
    sched.shutdown()


# --------------------------------------------------------------------------- 7. DQ

def test_dq_mid_run_forfeits_the_running_game(tmp_path):
    cfg = make_cfg(rounds=1, ko=2, parallel=1, ply_cap=80, pace=0.05)
    store, t = setup(tmp_path, cfg, TEAMS[:2])
    sink = Sink()
    sched = make_sched(store, t, cfg, sink=sink)
    sched.startup()
    wait_for(lambda: sink.of("move"), tick=sched.tick)
    [(gid, r)] = list(sched.running.items())
    spec = r.spec
    store.enqueue_command("dq", {"team_id": spec.white, "reason": "copied code"})
    sched.tick()
    assert not r.proc.is_alive() and gid not in sched.running
    res = {x.game_id: x for x in store.results()}[gid]
    assert res.termination is Termination.FORFEIT and res.result == "0-1"
    assert "copied code" in res.detail
    end = [d for d in sink.of("game_end") if d["game_id"] == gid][-1]
    assert end["termination"] == "forfeit" and end["result"] == "0-1"
    assert store.disqualified() == {spec.white: "copied code"}
    sched.shutdown()


# --------------------------------------------------------------------------- 8. unpairable

def test_unpairable_round_pauses_with_the_message(tmp_path):
    cfg = make_cfg(rounds=2, ko=2, parallel=2)
    store, t = setup(tmp_path, cfg, TEAMS[:2])       # round 2 would be a rematch
    sink = Sink()
    sched = make_sched(store, t, cfg, sink=sink)
    th = run_in_thread(sched)
    wait_for(lambda: sink.of("status") and sink.of("status")[-1]["paused"])
    sched.stop()
    th.join(60)
    st = sink.of("status")[-1]
    assert st["paused"] is True and st["message"].startswith("tournament stopped:")
    assert len(store.results()) == 2


# --------------------------------------------------------------------------- misc

def test_bad_commands_are_completed_as_failed_and_never_crash(tmp_path):
    cfg = make_cfg()
    store, t = setup(tmp_path, cfg)
    sched = make_sched(store, t, cfg)
    store.enqueue_command("frobnicate", {})
    store.enqueue_command("rerun", {"game_id": "nope"})
    store.enqueue_command("set_parallel", {})
    sched._process_commands()
    assert store.pending_commands() == []
    rows = store._read("SELECT name, ok, message FROM commands ORDER BY id")
    assert [(n, ok) for n, ok, _ in rows] == [("frobnicate", 0), ("rerun", 0),
                                              ("set_parallel", 0)]


def test_sink_errors_never_stop_the_scheduler(tmp_path):
    cfg = make_cfg()
    store, t = setup(tmp_path, cfg)

    def bad_sink(etype, data):
        raise RuntimeError("display down")

    sched = make_sched(store, t, cfg, sink=bad_sink)
    sched.startup()
    sched.tick()
    sched.shutdown()
    assert store._read("SELECT COUNT(*) FROM events WHERE kind='sink_error'")[0][0] > 0


def test_stopped_game_keeps_its_cpu_until_a_sweep_after_the_settle_time_succeeds(tmp_path):
    """A killed worker's in-flight `docker run` can still create a container: the CPU is freed
    only by a sweep run >= settle seconds after the stop, retried while Docker fails."""
    cfg = make_cfg()
    store, t = setup(tmp_path, cfg)
    clock = {"t": 1000.0}
    calls = []
    fail = {"left": 1}

    def flaky(run_id, game_id=None):
        calls.append((game_id, clock["t"]))
        if game_id is not None and fail["left"] > 0:
            fail["left"] -= 1
            raise InfraError("docker down")
        return []

    sched = Scheduler(store, t, cfg, transport_factory=SubFactory(), ncpu=10, sweeper=flaky,
                      now=lambda: clock["t"], settle=10.0)
    sched.slots.acquire()                           # CPU 1 held by a game that was stopped
    sched._quarantine(1, "S1-B1-G1")
    assert calls == [] and 1 not in sched.slots.free()     # not before the settle time
    clock["t"] += 9.9
    sched._retry_quarantine()
    assert calls == [] and 1 in sched.quarantine
    clock["t"] += 0.2                               # settle passed: sweep, which fails
    sched._retry_quarantine()
    assert calls == [("S1-B1-G1", 1010.1)] and 1 not in sched.slots.free()
    sched._retry_quarantine()                       # retried only after SWEEP_RETRY
    assert len(calls) == 1
    clock["t"] += 5.0
    sched._retry_quarantine()                       # now succeeds -> released
    assert len(calls) == 2 and sched.quarantine == {} and 1 in sched.slots.free()
    kinds = [k for (k,) in store._read("SELECT kind FROM events")]
    assert kinds.count("sweep_failed") == 1 and "slot_released" in kinds


def test_aborted_outcome_quarantines_but_a_clean_finish_releases_at_once(tmp_path):
    cfg = make_cfg()
    store, t = setup(tmp_path, cfg)
    t.advance()
    sched = Scheduler(store, t, cfg, transport_factory=SubFactory(), ncpu=10,
                      sweeper=lambda run_id, game_id=None: [], settle=10.0)
    [spec_a, spec_b] = store.claim_next(2)

    class _P:
        def is_alive(self): return False
        def join(self, timeout=None): pass

    from arena.scheduler import _Running
    for spec, cpu in ((spec_a, 1), (spec_b, 2)):
        assert sched.slots.acquire() == cpu
        sched.running[spec.game_id] = _Running(spec, cpu, cpu - 1, "tok", _P(), {"moves": []})
    sched._finish(sched.running[spec_a.game_id],
                  {"result": None, "termination": "aborted", "detail": "x", "cleanup_ok": True})
    assert 1 in sched.quarantine and 1 not in sched.slots.free()
    sched._finish(sched.running[spec_b.game_id],
                  {"result": "1-0", "termination": "checkmate", "detail": "", "plies": 3,
                   "clocks": {"white": 1.0, "black": 2.0}, "pgn": "*", "cleanup_ok": True})
    assert 2 in sched.slots.free() and 2 not in sched.quarantine


def test_a_killed_worker_does_not_wedge_the_other_games(tmp_path):
    """Each worker has its own queue: killing one mid-run never blocks another's messages."""
    cfg = make_cfg(rounds=1, ko=2, parallel=2, ply_cap=60, pace=0.02)
    store, t = setup(tmp_path, cfg, TEAMS[:4])
    sink = Sink()
    sched = make_sched(store, t, cfg, sink=sink)
    sched.startup()
    wait_for(lambda: len(sched.running) == 2 and len(sink.of("move")) > 4, tick=sched.tick)
    victim, other = list(sched.running.values())
    assert victim.q is not other.q
    victim.proc.kill()
    victim.proc.join(10)
    wait_for(lambda: other.spec.game_id in {r.game_id for r in store.results()},
             timeout=120, tick=sched.tick)
    sched.shutdown()


def test_record_error_puts_the_game_back_and_pauses(tmp_path):
    cfg = make_cfg()
    store, t = setup(tmp_path, cfg)
    t.advance()
    sched = make_sched(store, t, cfg)
    [spec] = store.claim_next(1)

    class _P:
        def is_alive(self): return False
        def join(self, timeout=None): pass

    from arena.scheduler import _Running
    cpu = sched.slots.acquire()
    r = _Running(spec, cpu, 0, "tok", _P(), {"moves": []})
    sched.running[spec.game_id] = r
    sched._finish(r, {"result": "1-0", "termination": "bogus", "detail": "", "plies": 1,
                      "clocks": {"white": 1.0, "black": 1.0}, "pgn": "*", "cleanup_ok": True})
    status = {s.game_id: st for s, st in store.games()}
    assert status[spec.game_id] is GameStatus.QUEUED
    assert store.get_control()["paused"] is True and spec.game_id in sched.message


def test_watchdog_aborts_a_game_that_never_ends(tmp_path):
    cfg = make_cfg(rounds=1, ko=2, parallel=1, ply_cap=200, pace=0.05)
    store, t = setup(tmp_path, cfg, TEAMS[:2])
    clock = {"t": 0.0}
    sink = Sink()
    sched = Scheduler(store, t, cfg, transport_factory=SubFactory(), event_sink=sink, ncpu=10,
                      sweeper=lambda run_id, game_id=None: [], poll=0.05, settle=0.0,
                      now=lambda: clock["t"])
    sched.startup()
    wait_for(lambda: sink.of("move"), tick=sched.tick)
    [(gid, r)] = list(sched.running.items())
    assert 300 < r.deadline < 2000                  # a generous bound from the clocks
    clock["t"] = r.deadline + 1
    sched.tick()
    end = [d for d in sink.of("game_end") if d["game_id"] == gid][0]
    assert end["termination"] == "aborted" and not r.proc.is_alive()
    assert "watchdog" in store.game_rows()[0]["reason"] or any(
        "watchdog" in (row["reason"] or "") for row in store.game_rows())
    sched.shutdown()


# --------------------------------------------------------------------------- rerun / void

def test_rerun_command_replays_a_finished_game(tmp_path):
    cfg = make_cfg(rounds=1, ko=2, parallel=2)
    store, t = setup(tmp_path, cfg, TEAMS[:2])
    sink = Sink()
    sched = make_sched(store, t, cfg, sink=sink)
    sched.startup()
    wait_for(sched.done, tick=sched.tick)
    first = {r.game_id: r for r in store.results()}
    target = "F-G1"
    assert target in first
    store.enqueue_command("rerun", {"game_id": target, "force": True})
    sched.tick()
    rows = store._read("SELECT ok, message FROM commands")
    assert rows[-1][0] == 1, rows
    wait_for(sched.done, tick=sched.tick)
    starts = [d["game_id"] for d in sink.of("game_start")]
    assert starts.count(target) == 2
    history = [r for r in store.results(include_void=True) if r.game_id == target]
    assert len(history) == 2 and len([r for r in store.results() if r.game_id == target]) == 1
    assert (store.dir / "pgn" / f"{target}.v1.pgn").exists()      # the voided copy is kept
    sched.shutdown()


def test_dq_void_through_the_scheduler_annuls_their_swiss_games(tmp_path):
    cfg = make_cfg(rounds=2, ko=2, parallel=1)
    store, t = setup(tmp_path, cfg, TEAMS[:4])
    sink = Sink()
    sched = make_sched(store, t, cfg, sink=sink)
    sched.startup()
    wait_for(lambda: len(store.results()) >= 2, tick=sched.tick)
    victim = store.results()[0].white
    played = [r.game_id for r in store.results() if victim in (r.white, r.black)]
    store.enqueue_command("dq", {"team_id": victim, "reason": "copied engine", "void": True})
    sched.tick()
    wait_for(sched.done, tick=sched.tick)
    status = {s.game_id: st for s, st in store.games()}
    assert all(status[g] is GameStatus.VOID for g in played)
    live = store.results()
    assert not [r for r in live if victim in (r.white, r.black)
                and r.termination is not Termination.FORFEIT]
    assert victim not in {row["team_id"] for row in t.display_standings()[:2]}
    assert t.champion() not in (None, victim)
    assert sink.of("standings")
    sched.shutdown()
