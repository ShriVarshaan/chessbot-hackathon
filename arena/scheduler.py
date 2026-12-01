"""Scheduler: runs the tournament on CPU slots, one OS process per game (PLAN 2.1, 2.7, 2.8).

One thread in the main process owns everything that matters:
  * it is the ONLY writer of results (T10a single-writer rule): workers (arena/worker.py) play
    a game and send the outcome back over a multiprocessing queue;
  * it asks `Tournament.advance()` for work and `store.claim_next()` for the next game;
  * it obeys the admin controls in the store (the CLI only ever writes the commands table);
  * it turns worker events into PROTOCOL §5 display events for `event_sink`.

Commands (`store.enqueue_command(name, args)`; T10d's CLI writes these):
    pause {}                     start nothing new; running games finish
    pause_now {}                 also stop running games; they go back to the queue (no retry used)
    resume {}
    set_parallel {"n": int}      1..8, clamped to the machine; lowering lets surplus slots drain
    rerun {"game_id": str, "force": bool}
    dq {"team_id": str, "reason": str, "void": bool}

CPU slots: slot i uses vCPU `reserve + i` (vCPU 0 stays with the host). A CPU is reused at
once only after a clean finish (the worker exited normally and both containers were confirmed
gone). After anything else (aborted game, crashed or killed worker, watchdog) the CPU is
quarantined: a `docker run` the dead worker had in flight can still create its container a
moment later, so the CPU is released only after a game-scoped sweep, run at least `settle`
seconds after the stop, confirms nothing is left (retried every 5 s while Docker fails).

Each worker gets its OWN queue: killing a worker mid-write can only corrupt that worker's
channel, which is then thrown away (a shared queue would wedge every other game).

Run at most one runner per results dir: `python -m arena start` holds a lock for that.
"""
from __future__ import annotations

import dataclasses
import multiprocessing
import queue as queue_mod
import signal
import threading
import time
import uuid
from typing import Callable

import chess

import arena  # noqa: F401  (puts starter_kit/ on sys.path)
from arena.models import GameResult, GameSpec, GameStatus, Termination
from arena.sandbox.cpus import MAX_PARALLEL, CpuSlots, available_cpus, available_memory, \
    clamp_parallel
from arena.sandbox.docker_transport import DockerTransport, sweep
from arena.store import Store, StoreError
from arena.tournament import Tournament, TournamentError, forfeit_pgn
from arena.worker import WorkerJob, run_worker
from harness.openings import opening_moves
from harness.transport import InfraError

POLL = 0.2               # seconds between ticks
SETTLE = 10.0            # seconds after a stop before the confirming sweep frees the CPU
SWEEP_RETRY = 5.0        # seconds between sweep attempts while Docker fails
SHUTDOWN_SETTLE = 2.0    # seconds shutdown waits before its final run-wide sweep
JOIN_TIMEOUT = 5.0       # seconds to wait for a worker that already sent its outcome
DEAD_TICKS = 2           # ticks a dead worker may stay silent before it counts as crashed
ABORTED_DETAIL = "aborted, will be replayed"
_MAX_MESSAGES = 10_000   # per tick, so a flood can't starve the loop


class DockerFactory:
    """Default transport factory: one hardened container per bot (picklable for spawn)."""

    def __init__(self, image: str = "arena-bot:1", docker_cmd: str = "docker"):
        self.image = image
        self.docker_cmd = docker_cmd

    def __call__(self, snapshot_dir: str, cpu: int, run_id: str, game_id: str, color: str):
        return DockerTransport(snapshot_dir, cpu, run_id, game_id, color, self.image,
                               self.docker_cmd)


docker_factory = DockerFactory()


def _docker_sweeper(run_id: str, game_id: str | None = None) -> list[str]:
    return sweep(run_id, game_id=game_id)


@dataclasses.dataclass
class _Running:
    spec: GameSpec
    cpu: int
    slot: int
    token: str
    proc: multiprocessing.process.BaseProcess
    state: dict                      # SlotState for the display
    q: object = None                 # this worker's own multiprocessing.Queue
    deadline: float = float("inf")   # watchdog: abort the game if still running after this
    outcome: dict | None = None
    dead_ticks: int = 0


class Scheduler:
    def __init__(self, store: Store, tournament: Tournament, cfg: dict,
                 transport_factory: Callable = docker_factory,
                 event_sink: Callable[[str, dict], None] | None = None,
                 now: Callable[[], float] = time.monotonic, *,
                 ncpu: int | None = None, mem_total: int | None = None,
                 sweeper: Callable | None = None, reserve: int = 1, poll: float = POLL,
                 settle: float = SETTLE):
        self.store = store
        self.t = tournament
        self.cfg = cfg
        self.factory = transport_factory
        self.sink = event_sink
        self.now = now
        self.poll = poll
        self.settle = settle
        self.sweeper = sweeper or _docker_sweeper
        if ncpu is None:                       # the real machine: ask the Docker engine
            ncpu = available_cpus()
            if mem_total is None:
                mem_total = available_memory()
        self.ncpu, self.mem_total = ncpu, mem_total
        self.max_parallel, _ = clamp_parallel(MAX_PARALLEL, ncpu, mem_total)
        self.reserve = reserve
        self.slots = CpuSlots(self.max_parallel, reserve)
        run = cfg.get("run", {})
        self.max_retries = int(run.get("max_retries", 2))
        self.title = cfg.get("tournament", {}).get("name", "Chess Bot Arena")
        ctl = store.get_control()
        self.run_id: str = ctl["run_id"]
        self.message = ""
        self.parallel, warn = self._clamp(ctl.get("parallel") or run.get("parallel", 4))
        if warn:
            self.message = warn
        self.running: dict[str, _Running] = {}
        # cpu -> (game whose containers aren't confirmed gone, earliest time to sweep)
        self.quarantine: dict[int, tuple[str, float]] = {}
        self.start_log: list[tuple[str, int, int, int]] = []   # (game, cpu, parallel, running)
        self._ctx = multiprocessing.get_context("spawn")
        self._stop = threading.Event()
        self._last_status: dict | None = None
        self._names: dict[str, str] = {}

    # ------------------------------------------------------------------ public
    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        """Run until the tournament is done or stop() / SIGINT / SIGTERM."""
        restore = self._install_signals()
        try:
            self.startup()
            while not self._stop.is_set():
                self.tick()
                if self.done():
                    break
                self._stop.wait(self.poll)
        finally:
            self.shutdown()
            for sig, old in restore:
                signal.signal(sig, old)

    def startup(self) -> None:
        self.store.log_event("runner_start", {"parallel": self.parallel,
                                              "max_parallel": self.max_parallel})
        n = self.store.requeue_running()
        if n:
            self.store.log_event("resume", {"requeued": n})
        self.sweeper(self.run_id)           # stale containers of an earlier run of this event
        self._emit("layout", {"parallel": self.parallel})
        self._emit_tables()
        self._emit_status(force=True)

    def done(self) -> bool:
        return self.t.phase() == "done" and not self.running

    def tick(self) -> None:
        self._process_commands()
        self._reap()
        self._retry_quarantine()
        if not self._paused():
            try:
                before = self.t.phase()
                self.t.advance()
                if self.t.phase() != before:
                    self._emit_tables()
            except TournamentError as exc:
                self._pause(f"tournament stopped: {exc}")
                self.store.log_event("tournament_error", {"error": str(exc)})
            else:
                self._start_games()
        self._emit_status()

    def shutdown(self) -> None:
        """Stop every worker; their games go back to the queue for the next start. Then, after
        a short settle (a dead worker's in-flight `docker run` may still create a container),
        sweep the whole run once more."""
        killed = False
        for gid in list(self.running):
            r = self.running[gid]
            self._kill_worker(r)
            self.store.unclaim(gid)
            self._emit_game_end(r, None, "aborted", "runner stopped, will be replayed")
            killed = True
        if killed or self.quarantine:
            time.sleep(min(SHUTDOWN_SETTLE, self.settle))
            try:
                self.sweeper(self.run_id)
                self.quarantine.clear()
            except InfraError as exc:
                self.store.log_event("sweep_failed", {"run_id": self.run_id, "error": str(exc)})
        self._emit_status()

    def snapshot(self) -> dict:
        width = max([self.parallel] + [r.slot + 1 for r in self.running.values()])
        slots: list[dict | None] = [None] * width
        for r in self.running.values():
            slots[r.slot] = r.state
        return {"title": self.title, "layout": {"parallel": self.parallel}, "slots": slots,
                "standings": self.t.display_standings(), "bracket": self.t.display_bracket(),
                "status": self._status_dict()}

    # ------------------------------------------------------------------ commands
    def _process_commands(self) -> None:
        for cid, name, args in self.store.pending_commands():
            try:
                ok, msg = True, self._command(name, args or {})
            except (TournamentError, StoreError, ValueError, KeyError, TypeError) as exc:
                ok, msg = False, f"{name} failed: {exc}"
            self.store.complete_command(cid, ok, msg)
            self.store.log_event("command", {"name": name, "args": args, "ok": ok,
                                             "message": msg})

    def _command(self, name: str, args: dict) -> str:
        if name == "pause":
            self._pause("paused by the organiser")
            return "paused: running games will finish"
        if name == "pause_now":
            self._pause("paused by the organiser (running games stopped)")
            for gid in list(self.running):
                r = self.running[gid]
                self._kill_worker(r)
                self.store.unclaim(gid)
                self._emit_game_end(r, None, "aborted",
                                    "stopped by the organiser, will be replayed")
            return "paused: running games stopped and requeued"
        if name == "resume":
            self.store.set_control(paused=False)
            self.message = ""
            for r in self.running.values():      # T06: the display re-syncs its clocks
                if r.state.get("turn"):
                    self._emit("turn", {"slot": r.slot, "game_id": r.spec.game_id,
                                        "color": r.state["turn"],
                                        "clocks": dict(r.state["clocks"])})
            return "resumed"
        if name == "set_parallel":
            n, warn = self._clamp(int(args["n"]))
            self.parallel = n
            self.store.set_control(parallel=n)
            self._emit("layout", {"parallel": n})
            self.message = warn or ""
            return warn or f"parallel set to {n}"
        if name == "rerun":
            self.t.rerun(str(args["game_id"]), force=bool(args.get("force", False)))
            return f"{args['game_id']} queued to be played again"
        if name == "dq":
            return self._disqualify(str(args["team_id"]), str(args.get("reason", "")),
                                    bool(args.get("void", False)))
        raise ValueError(f"unknown command {name!r}")

    def _disqualify(self, team_id: str, reason: str, void: bool) -> str:
        affected = self.t.disqualify(team_id, reason, void=void)
        note = f"{team_id} disqualified: {reason}"
        forfeited = []
        running_now = {s.game_id for s, st in self.store.games(GameStatus.RUNNING)}
        for gid in affected:
            if gid not in running_now:
                continue
            r = self.running.get(gid)
            if r is not None:
                self._kill_worker(r)
            spec = self.store.game(gid)
            winner = spec.black if spec.white == team_id else spec.white
            res = self.t.forfeit_result(gid, winner, note)
            self.store.record_result(res, forfeit_pgn(res), {"reason": note})
            self.t.on_result(res)
            if r is not None:
                self._emit_game_end(r, res.result, Termination.FORFEIT.value, note)
            forfeited.append(gid)
        self._emit_tables()
        extra = f"; running games forfeited: {', '.join(forfeited)}" if forfeited else ""
        return f"{note} ({len(affected)} games affected{extra})"

    # ------------------------------------------------------------------ workers
    def _reap(self) -> None:
        for gid in list(self.running):
            r = self.running[gid]
            for _ in range(_MAX_MESSAGES):
                try:
                    kind, token, data = r.q.get_nowait()
                except queue_mod.Empty:
                    break
                except (OSError, EOFError, ValueError):
                    break                      # a broken channel: the liveness check decides
                if token != r.token:
                    continue
                if kind == "event":
                    self._on_worker_event(r, data)
                elif kind == "outcome":
                    r.outcome = data
            if r.outcome is not None:
                r.proc.join(JOIN_TIMEOUT)
                if r.proc.is_alive():
                    self._terminate(r.proc)
                self._finish(r, r.outcome)
            elif not r.proc.is_alive():
                r.dead_ticks += 1
                if r.dead_ticks >= DEAD_TICKS:
                    code = r.proc.exitcode
                    self._finish(r, {"result": None, "termination": "aborted",
                                     "detail": f"worker crashed (exit code {code})",
                                     "cleanup_ok": False})
            elif self.now() > r.deadline:
                self._terminate(r.proc)
                self._finish(r, {"result": None, "termination": "aborted",
                                 "detail": "watchdog: the game ran far longer than its clocks "
                                           "allow; worker stopped", "cleanup_ok": False})

    def _on_worker_event(self, r: _Running, data: dict) -> None:
        etype = data.pop("type", None)
        st = r.state
        if etype == "turn":
            st["turn"] = data.get("color")
            st["clocks"] = data.get("clocks", st["clocks"])
            self._emit("turn", data)
        elif etype == "move":
            st["moves"].append(data.get("uci"))
            st["fen"] = data.get("fen", st["fen"])
            st["clocks"] = data.get("clocks", st["clocks"])
            st["turn"] = None
            self._emit("move", data)
        # game_end from the worker is dropped: the scheduler emits it after recording

    def _finish(self, r: _Running, out: dict) -> None:
        """Record a finished game (main process only), then free its slot."""
        gid = r.spec.game_id
        del self.running[gid]
        self._close_channel(r)
        if out.get("cleanup_ok") and out.get("termination") != "aborted":
            self._release(r.cpu, gid)
        else:
            self._quarantine(r.cpu, gid)
        try:
            if out["termination"] == "aborted":
                status = self.store.mark_aborted(gid, out.get("detail", "")[:500],
                                                 self.max_retries)
                self._emit_game_end(r, None, "aborted", ABORTED_DETAIL)
                if status is GameStatus.NEEDS_ADMIN:
                    self._pause(f"game {gid} needs the organiser after repeated faults "
                                f"({out.get('detail', '')[:200]}); fix it, then `rerun {gid}`")
                return
            res = GameResult(
                game_id=gid, white=r.spec.white, black=r.spec.black, result=out["result"],
                termination=Termination(out["termination"]), plies=out["plies"],
                white_time_left=out["clocks"]["white"], black_time_left=out["clocks"]["black"],
                detail=out.get("detail", ""))
            self.store.record_result(res, out["pgn"], self._detail_json(r, out))
            self.t.on_result(res)
            self._emit_game_end(r, res.result, res.termination.value, res.detail)
            self._emit_tables()
        except (StoreError, TournamentError, ValueError, KeyError) as exc:
            self.store.log_event("record_error", {"game_id": gid, "error": str(exc)})
            if self.store.unclaim(gid):        # never leave it "running" with no worker
                self._pause(f"could not record game {gid} ({str(exc)[:200]}); it was put back "
                            f"in the queue; check the logs, then resume")

    def _detail_json(self, r: _Running, out: dict) -> dict:
        return {"game_id": r.spec.game_id, "cpu": r.cpu, "slot": r.slot,
                "white": r.spec.white, "black": r.spec.black, "result": out["result"],
                "termination": out["termination"], "detail": out.get("detail", ""),
                "moves": out.get("moves", []), "records": out.get("records", []),
                "allowance": out.get("allowance", {}), "ping_rtts": out.get("ping_rtts", {}),
                "clocks": out.get("clocks", {}),
                "stderr_tail": {c: (i or {}).get("stderr_tail", "")
                                for c, i in out.get("exit_info", {}).items()},
                "exit_info": {c: ({k: v for k, v in i.items() if k != "stderr_tail"}
                                  if i else None)
                              for c, i in out.get("exit_info", {}).items()}}

    def _start_games(self) -> None:
        while len(self.running) < self.parallel:
            free = [c for c in self.slots.free() if c < self.reserve + self.parallel]
            if not free:
                return
            specs = self.store.claim_next(1)
            if not specs:
                return
            cpu = self.slots.acquire()         # the lowest free CPU, which is within range
            self._start(specs[0], cpu)

    def _start(self, spec: GameSpec, cpu: int) -> None:
        gid = spec.game_id
        teams = {t.team_id: t for t in self.store.teams()}
        missing = [tid for tid in (spec.white, spec.black)
                   if tid not in teams or not teams[tid].snapshot]
        if missing:
            self._release(cpu, gid)
            status = self.store.mark_aborted(gid, f"no snapshot for {', '.join(missing)}",
                                             self.max_retries)
            if status is GameStatus.NEEDS_ADMIN:
                self._pause(f"game {gid}: no accepted submission for {', '.join(missing)}")
            return
        self._names = {tid: t.name for tid, t in teams.items()}
        slot = cpu - self.reserve
        token = uuid.uuid4().hex
        book = list(opening_moves(spec.opening_index))
        board = chess.Board()
        for uci in book:
            board.push_uci(uci)
        clocks = {"white": spec.tc_white.base, "black": spec.tc_black.base}
        start = {"slot": slot, "game_id": gid, "stage": spec.stage.value, "round": spec.round,
                 "white": {"id": spec.white, "name": teams[spec.white].name},
                 "black": {"id": spec.black, "name": teams[spec.black].name},
                 "fen": board.fen(), "moves": book, "clocks": clocks,
                 "armageddon": spec.armageddon}
        job = WorkerJob(token=token, game_id=gid, slot=slot, cpu=cpu, run_id=self.run_id,
                        snapshots={"white": teams[spec.white].snapshot,
                                   "black": teams[spec.black].snapshot},
                        game_cfg=self._game_cfg(spec, book, teams), factory=self.factory)
        q = self._ctx.Queue()
        proc = self._ctx.Process(target=run_worker, args=(job, q),
                                 name=f"arena-game-{gid}", daemon=True)
        state = {**start, "moves": list(book), "clocks": dict(clocks), "turn": None}
        self.running[gid] = _Running(spec, cpu, slot, token, proc, state, q,
                                     self.now() + self._watchdog_limit(job.game_cfg))
        try:
            proc.start()
        except OSError as exc:
            self._close_channel(self.running.pop(gid))
            self._release(cpu, gid)
            self.store.mark_aborted(gid, f"cannot start worker: {exc}", self.max_retries)
            return
        self.start_log.append((gid, cpu, self.parallel, len(self.running)))
        self.store.log_event("game_started", {"game_id": gid, "cpu": cpu,
                                              "parallel": self.parallel,
                                              "running": len(self.running),
                                              "worker_pid": proc.pid})
        self._emit("game_start", start)

    def _game_cfg(self, spec: GameSpec, book: list[str], teams: dict) -> dict:
        tm = self.cfg.get("time", {})
        kw = {"book": tuple(book),
              "white_base": spec.tc_white.base, "white_inc": spec.tc_white.increment,
              "black_base": spec.tc_black.base, "black_inc": spec.tc_black.increment,
              "ply_cap": spec.ply_cap,
              "headers": {"Event": self.title, "Round": f"{spec.stage.value} {spec.round}",
                          "White": teams[spec.white].name, "Black": teams[spec.black].name,
                          "GameId": spec.game_id}}
        for key in ("pace", "startup_timeout", "allowance_cap", "wake_allowance", "ping_count"):
            if key in tm:
                kw[key] = tm[key]
        return kw

    @staticmethod
    def _watchdog_limit(game_cfg: dict) -> float:
        """Generous wall-clock bound for one game: boot, imports, pings, both full clocks."""
        plies = game_cfg.get("ply_cap", 150)
        pace = game_cfg.get("pace", 0.25)
        inc = max(game_cfg.get("white_inc", 0.5), game_cfg.get("black_inc", 0.5))
        return (2 * 60.0 + 2 * game_cfg.get("startup_timeout", 10.0)
                + 2 * game_cfg.get("ping_count", 10) * (pace + 0.1)
                + game_cfg.get("white_base", 30.0) + game_cfg.get("black_base", 30.0)
                + plies * (inc + pace + 0.1) + 60.0)

    def _kill_worker(self, r: _Running) -> None:
        """Stop a running game's worker; its CPU stays quarantined until a sweep confirms it."""
        self._terminate(r.proc)
        self.running.pop(r.spec.game_id, None)
        self._close_channel(r)
        self._quarantine(r.cpu, r.spec.game_id)

    @staticmethod
    def _close_channel(r: _Running) -> None:
        """Throw a worker's queue away (it may hold a half-written message if killed)."""
        if r.q is None:
            return
        try:
            r.q.cancel_join_thread()
            r.q.close()
        except (OSError, ValueError):
            pass

    def _release(self, cpu: int, game_id: str) -> None:
        self.slots.release(cpu)
        self.store.log_event("slot_released", {"game_id": game_id, "cpu": cpu})

    @staticmethod
    def _terminate(proc) -> None:
        if proc.is_alive():
            proc.terminate()
            proc.join(3.0)
        if proc.is_alive():
            proc.kill()
            proc.join(3.0)

    def _quarantine(self, cpu: int, game_id: str) -> None:
        self.quarantine[cpu] = (game_id, self.now() + self.settle)
        self._retry_quarantine()               # settle 0 (tests): sweep and free at once

    def _sweep_game(self, cpu: int, game_id: str) -> bool:
        try:
            self.sweeper(self.run_id, game_id=game_id)
            return True
        except InfraError as exc:
            self.quarantine[cpu] = (game_id, self.now() + SWEEP_RETRY)
            self.store.log_event("sweep_failed", {"game_id": game_id, "cpu": cpu,
                                                  "error": str(exc)})
            return False

    def _retry_quarantine(self) -> None:
        for cpu, (gid, due) in list(self.quarantine.items()):
            if self.now() < due:
                continue
            if self._sweep_game(cpu, gid):
                del self.quarantine[cpu]
                self._release(cpu, gid)

    # ------------------------------------------------------------------ helpers
    def _clamp(self, n: int) -> tuple[int, str | None]:
        if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= MAX_PARALLEL:
            raise ValueError(f"parallel must be 1..{MAX_PARALLEL}, got {n!r}")
        got, warn = clamp_parallel(n, self.ncpu, self.mem_total)
        return got, warn

    def _paused(self) -> bool:
        return bool(self.store.get_control().get("paused"))

    def _pause(self, message: str) -> None:
        self.store.set_control(paused=True)
        self.message = message
        self._emit_status()

    def _status_dict(self) -> dict:
        phase = self.t.phase()
        return {"phase": phase if phase in ("swiss", "knockout", "done") else "idle",
                "round": self.t.current()[1], "paused": self._paused(),
                "message": self.message}

    def _emit_status(self, force: bool = False) -> None:
        st = self._status_dict()
        if force or st != self._last_status:
            self._last_status = st
            self._emit("status", st)

    def _emit_tables(self) -> None:
        self._emit("standings", {"rows": self.t.display_standings()})
        bracket = self.t.display_bracket()
        if bracket is not None:
            self._emit("bracket", bracket)

    def _emit_game_end(self, r: _Running, result, termination: str, detail: str) -> None:
        self._emit("game_end", {"slot": r.slot, "game_id": r.spec.game_id, "result": result,
                                "termination": termination, "detail": detail})

    def _emit(self, etype: str, data: dict) -> None:
        if self.sink is None:
            return
        try:
            self.sink(etype, data)
        except Exception as exc:               # a broken sink never stops the tournament
            try:
                self.store.log_event("sink_error", {"event": etype, "error": str(exc)})
            except Exception:
                pass

    def _install_signals(self) -> list:
        if threading.current_thread() is not threading.main_thread():
            return []
        restore = []
        for sig in (signal.SIGINT, getattr(signal, "SIGTERM", None),
                    getattr(signal, "SIGHUP", None)):
            if sig is None:
                continue
            try:
                restore.append((sig, signal.signal(sig, lambda *_: self._stop.set())))
            except (ValueError, OSError):
                pass
        return restore
