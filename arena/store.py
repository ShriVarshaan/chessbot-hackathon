"""Durable tournament state: SQLite (WAL) plus PGN/JSON files.

The admin CLI and the runner each open their own `Store` on the same directory.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
import threading
import time
import uuid
from pathlib import Path

from arena.models import (
    GameResult, GameSpec, GameStatus, Stage, Team, TimeControl, Termination,
)


class StoreError(Exception):
    pass


_SCHEMA = """
CREATE TABLE IF NOT EXISTS teams(
  team_id TEXT PRIMARY KEY, name TEXT NOT NULL, draw_order INTEGER NOT NULL,
  snapshot TEXT, dq_reason TEXT);
CREATE TABLE IF NOT EXISTS games(
  seq INTEGER PRIMARY KEY AUTOINCREMENT, game_id TEXT UNIQUE NOT NULL,
  spec TEXT NOT NULL, stage TEXT NOT NULL, round INTEGER NOT NULL,
  status TEXT NOT NULL, retries INTEGER NOT NULL DEFAULT 0, reason TEXT);
CREATE TABLE IF NOT EXISTS results(
  id INTEGER PRIMARY KEY AUTOINCREMENT, game_id TEXT NOT NULL, data TEXT NOT NULL,
  voided INTEGER NOT NULL DEFAULT 0, void_reason TEXT, recorded_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS rounds(
  stage TEXT NOT NULL, round INTEGER NOT NULL, payload TEXT NOT NULL,
  PRIMARY KEY(stage, round));
CREATE TABLE IF NOT EXISTS control(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS commands(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, args TEXT NOT NULL,
  done INTEGER NOT NULL DEFAULT 0, ok INTEGER, message TEXT, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, kind TEXT NOT NULL,
  data TEXT NOT NULL);
"""

_CONTROL_KEYS = ("paused", "parallel", "phase", "run_id")


def _spec_to_json(g: GameSpec) -> str:
    return json.dumps({
        "game_id": g.game_id, "stage": g.stage.value, "round": g.round,
        "match_id": g.match_id, "white": g.white, "black": g.black,
        "opening_index": g.opening_index,
        "tc_white": [g.tc_white.base, g.tc_white.increment],
        "tc_black": [g.tc_black.base, g.tc_black.increment],
        "ply_cap": g.ply_cap, "armageddon": g.armageddon})


def _spec_from_json(s: str) -> GameSpec:
    d = json.loads(s)
    return GameSpec(
        game_id=d["game_id"], stage=Stage(d["stage"]), round=d["round"],
        match_id=d["match_id"], white=d["white"], black=d["black"],
        opening_index=d["opening_index"], tc_white=TimeControl(*d["tc_white"]),
        tc_black=TimeControl(*d["tc_black"]), ply_cap=d["ply_cap"],
        armageddon=d["armageddon"])


def _res_to_json(r: GameResult) -> str:
    return json.dumps({
        "game_id": r.game_id, "white": r.white, "black": r.black,
        "result": r.result, "termination": r.termination.value, "plies": r.plies,
        "white_time_left": r.white_time_left, "black_time_left": r.black_time_left,
        "detail": r.detail, "pgn_path": r.pgn_path})


def _res_from_json(s: str) -> GameResult:
    d = json.loads(s)
    d["termination"] = Termination(d["termination"])
    return GameResult(**d)


def _fsync_dir(path: Path) -> None:
    """Best-effort directory fsync (not supported on Windows)."""
    if sys.platform == "win32":
        return
    try:
        fd = os.open(str(path), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    _fsync_dir(path.parent)


# Serialises the whole of record_result between Store instances in one process
# (Windows emulates O_APPEND and os.replace fails on a file another thread is
# replacing). Cross-process safety is provided only by the DB step.
_RECORD_LOCK = threading.RLock()


class Store:
    def __init__(self, results_dir: str | Path, allow_drvfs: bool = False):
        d = Path(results_dir)
        real = os.path.realpath(str(d))
        if (not allow_drvfs and sys.platform.startswith("linux")
                and re.match(r"^/mnt/[A-Za-z]/", real)):
            raise StoreError(
                "results dir is on a Windows drive (drvfs); SQLite WAL is unsafe "
                "there — use a path in the WSL filesystem")
        self.dir = d
        (d / "pgn").mkdir(parents=True, exist_ok=True)
        (d / "games").mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(d / "tournament.db"), check_same_thread=False,
                                   isolation_level=None, timeout=5.0)
        try:
            for attempt in range(5):
                try:
                    self._init_db()
                    break
                except sqlite3.OperationalError:
                    if attempt == 4:
                        raise
                    time.sleep(0.2)
        except BaseException:
            self._db.close()
            raise

    def _init_db(self) -> None:
        with self._lock:
            self._db.execute("PRAGMA busy_timeout=5000")
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=NORMAL")
            self._db.executescript(_SCHEMA)
            self._tx_begin()
            try:
                for k, v in (("paused", False), ("parallel", None), ("phase", "setup"),
                             ("run_id", uuid.uuid4().hex)):
                    self._db.execute("INSERT OR IGNORE INTO control VALUES(?,?)",
                                     (k, json.dumps(v)))
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise

    # ---- helpers
    def _tx_begin(self):
        self._db.execute("BEGIN IMMEDIATE")

    def _write(self, sql: str, args=()) -> sqlite3.Cursor:
        with self._lock:
            return self._db.execute(sql, args)

    def _read(self, sql: str, args=()) -> list:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ---- teams
    def add_team(self, team: Team) -> None:
        """Upsert by team_id. Never clears a stored snapshot or DQ state."""
        self._write(
            "INSERT INTO teams(team_id,name,draw_order,snapshot) VALUES(?,?,?,?) "
            "ON CONFLICT(team_id) DO UPDATE SET name=excluded.name, "
            "draw_order=excluded.draw_order, "
            "snapshot=COALESCE(excluded.snapshot, snapshot)",
            (team.team_id, team.name, team.draw_order, team.snapshot))

    def set_snapshot(self, team_id: str, snapshot: str) -> None:
        cur = self._write("UPDATE teams SET snapshot=? WHERE team_id=?",
                          (snapshot, team_id))
        if cur.rowcount == 0:
            raise StoreError(f"unknown team {team_id}")

    def set_disqualified(self, team_id: str, reason: str) -> None:
        cur = self._write("UPDATE teams SET dq_reason=? WHERE team_id=?",
                          (reason, team_id))
        if cur.rowcount == 0:
            raise StoreError(f"unknown team {team_id}")

    def teams(self, include_dq: bool = True) -> list[Team]:
        q = "SELECT team_id,name,draw_order,snapshot FROM teams"
        if not include_dq:
            q += " WHERE dq_reason IS NULL"
        return [Team(*r) for r in self._read(q + " ORDER BY draw_order, team_id")]

    def disqualified(self) -> dict[str, str]:
        return dict(self._read(
            "SELECT team_id,dq_reason FROM teams WHERE dq_reason IS NOT NULL"))

    # ---- games
    def add_games(self, specs: list[GameSpec]) -> None:
        with self._lock:
            self._tx_begin()
            try:
                for g in specs:
                    self._db.execute(
                        "INSERT OR IGNORE INTO games(game_id,spec,stage,round,status) "
                        "VALUES(?,?,?,?,?)",
                        (g.game_id, _spec_to_json(g), g.stage.value, g.round,
                         GameStatus.QUEUED.value))
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise

    def game(self, game_id: str) -> GameSpec:
        rows = self._read("SELECT spec FROM games WHERE game_id=?", (game_id,))
        if not rows:
            raise StoreError(f"unknown game {game_id}")
        return _spec_from_json(rows[0][0])

    def _status(self, game_id: str) -> GameStatus:
        rows = self._read("SELECT status FROM games WHERE game_id=?", (game_id,))
        if not rows:
            raise StoreError(f"unknown game {game_id}")
        return GameStatus(rows[0][0])

    def games(self, status: GameStatus | None = None, stage: Stage | None = None,
              round: int | None = None) -> list[tuple[GameSpec, GameStatus]]:
        where, args = [], []
        if status is not None:
            where.append("status=?"); args.append(status.value)
        if stage is not None:
            where.append("stage=?"); args.append(stage.value)
        if round is not None:
            where.append("round=?"); args.append(round)
        q = "SELECT spec,status FROM games"
        if where:
            q += " WHERE " + " AND ".join(where)
        return [(_spec_from_json(s), GameStatus(st))
                for s, st in self._read(q + " ORDER BY seq", args)]

    def claim_next(self, limit: int = 1) -> list[GameSpec]:
        if limit < 1:
            raise ValueError("limit must be >= 1")
        with self._lock:
            self._tx_begin()
            try:
                rows = self._db.execute(
                    "SELECT game_id,spec FROM games WHERE status=? ORDER BY seq LIMIT ?",
                    (GameStatus.QUEUED.value, limit)).fetchall()
                for gid, _ in rows:
                    self._db.execute("UPDATE games SET status=? WHERE game_id=?",
                                     (GameStatus.RUNNING.value, gid))
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
        return [_spec_from_json(s) for _, s in rows]

    def mark_running(self, game_id: str) -> None:
        cur = self._write(
            "UPDATE games SET status=?, reason=NULL WHERE game_id=? AND status IN (?,?)",
            (GameStatus.RUNNING.value, game_id,
             GameStatus.QUEUED.value, GameStatus.RUNNING.value))
        if cur.rowcount == 0:
            raise StoreError(
                f"cannot mark game {game_id} running: unknown or not queued/running")

    def _db_record(self, result: GameResult) -> None:
        """Step 4: one transaction that re-checks not-DONE. Only this DB step is
        guaranteed correct across processes; the file steps are serialised by
        _RECORD_LOCK within one process only."""
        with self._lock:
            self._tx_begin()
            try:
                cur = self._db.execute(
                    "UPDATE games SET status=?, reason=NULL WHERE game_id=? AND status!=?",
                    (GameStatus.DONE.value, result.game_id, GameStatus.DONE.value))
                if cur.rowcount == 0:
                    raise StoreError(
                        f"game {result.game_id} unknown or already has a result")
                self._db.execute(
                    "INSERT INTO results(game_id,data,recorded_at) VALUES(?,?,?)",
                    (result.game_id, _res_to_json(result), time.time()))
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise

    def _archive_old_files(self, gid: str) -> None:
        n = self._read("SELECT COUNT(*) FROM results WHERE game_id=? AND voided=1",
                       (gid,))[0][0]
        if n == 0:
            return
        for sub, ext in (("pgn", "pgn"), ("games", "json")):
            cur = self.dir / sub / f"{gid}.{ext}"
            dst = self.dir / sub / f"{gid}.v{n}.{ext}"
            if cur.exists() and not dst.exists():
                os.replace(cur, dst)

    def record_result(self, result: GameResult, pgn_text: str, detail_json: dict) -> None:
        gid = result.game_id
        with _RECORD_LOCK, self._lock:
            if self._status(gid) is GameStatus.DONE:
                raise StoreError(f"game {gid} already has a result")
            try:
                self._archive_old_files(gid)
                _atomic_write(self.dir / "pgn" / f"{gid}.pgn", pgn_text)
                allp = self.dir / "all_games.pgn"
                existed = allp.exists()
                entry = (pgn_text if pgn_text.endswith("\n") else pgn_text + "\n") + "\n"
                with open(allp, "a", encoding="utf-8", newline="\n") as f:
                    f.write(entry)
                    f.flush()
                    os.fsync(f.fileno())
                if not existed:
                    _fsync_dir(self.dir)
                _atomic_write(self.dir / "games" / f"{gid}.json",
                              json.dumps(detail_json, indent=1))
            except OSError as e:
                raise StoreError(f"writing files for game {gid} failed: {e}") from e
            self._db_record(result)

    def mark_aborted(self, game_id: str, reason: str, max_retries: int = 2) -> GameStatus:
        """Abort a running/queued game. max_retries=2 means two requeues are
        allowed; the third abort yields NEEDS_ADMIN."""
        with self._lock:
            self._tx_begin()
            try:
                cur = self._db.execute(
                    "UPDATE games SET retries=retries+1, reason=?, status=CASE "
                    "WHEN retries+1<=? THEN ? ELSE ? END WHERE game_id=? "
                    "AND status IN (?,?)",
                    (reason, max_retries, GameStatus.QUEUED.value,
                     GameStatus.NEEDS_ADMIN.value, game_id,
                     GameStatus.RUNNING.value, GameStatus.QUEUED.value))
                if cur.rowcount == 0:
                    raise StoreError(
                        f"cannot abort game {game_id}: unknown or not running/queued")
                status = GameStatus(self._db.execute(
                    "SELECT status FROM games WHERE game_id=?", (game_id,)).fetchone()[0])
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
        return status

    def void_game(self, game_id: str, reason: str) -> None:
        with self._lock:
            self._tx_begin()
            try:
                cur = self._db.execute(
                    "UPDATE games SET status=?, reason=? WHERE game_id=? "
                    "AND status IN (?,?)",
                    (GameStatus.VOID.value, reason, game_id,
                     GameStatus.DONE.value, GameStatus.NEEDS_ADMIN.value))
                if cur.rowcount == 0:
                    raise StoreError(
                        f"cannot void game {game_id}: unknown or not done/needs_admin")
                self._db.execute(
                    "UPDATE results SET voided=1, void_reason=? "
                    "WHERE game_id=? AND voided=0", (reason, game_id))
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise

    def requeue(self, game_id: str) -> None:
        cur = self._write(
            "UPDATE games SET status=?, retries=0, reason=NULL WHERE game_id=? "
            "AND status IN (?,?,?)",
            (GameStatus.QUEUED.value, game_id, GameStatus.VOID.value,
             GameStatus.ABORTED.value, GameStatus.NEEDS_ADMIN.value))
        if cur.rowcount == 0:
            raise StoreError(
                f"cannot requeue game {game_id}: unknown or not void/aborted/needs_admin")

    def results(self, include_void: bool = False) -> list[GameResult]:
        q = "SELECT data FROM results"
        if not include_void:
            q += " WHERE voided=0"
        return [_res_from_json(r[0]) for r in self._read(q + " ORDER BY id")]

    def unclaim(self, game_id: str) -> bool:
        """RUNNING -> QUEUED without touching the retry count (pause --now, shutdown): the
        game was stopped by the organiser, not by a fault. False if it was not running."""
        cur = self._write("UPDATE games SET status=? WHERE game_id=? AND status=?",
                          (GameStatus.QUEUED.value, game_id, GameStatus.RUNNING.value))
        return cur.rowcount == 1

    def requeue_running(self) -> int:
        cur = self._write("UPDATE games SET status=? WHERE status=?",
                          (GameStatus.QUEUED.value, GameStatus.RUNNING.value))
        return cur.rowcount

    # ---- rounds
    def save_round(self, stage: Stage, round: int, payload: dict) -> None:
        self._write("INSERT OR IGNORE INTO rounds VALUES(?,?,?)",
                    (stage.value, round, json.dumps(payload)))

    def load_round(self, stage: Stage, round: int) -> dict | None:
        rows = self._read("SELECT payload FROM rounds WHERE stage=? AND round=?",
                          (stage.value, round))
        return json.loads(rows[0][0]) if rows else None

    def rounds(self) -> list[tuple[Stage, int, dict]]:
        return [(Stage(s), r, json.loads(p)) for s, r, p in self._read(
            "SELECT stage,round,payload FROM rounds ORDER BY rowid")]

    # ---- control / commands
    def get_control(self) -> dict:
        return {k: json.loads(v) for k, v in self._read("SELECT key,value FROM control")}

    def set_control(self, **fields) -> None:
        bad = set(fields) - set(_CONTROL_KEYS)
        if bad:
            raise StoreError(f"unknown control fields: {sorted(bad)}")
        with self._lock:
            self._tx_begin()
            try:
                for k, v in fields.items():
                    self._db.execute("INSERT OR REPLACE INTO control VALUES(?,?)",
                                     (k, json.dumps(v)))
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise

    def enqueue_command(self, name: str, args: dict) -> int:
        cur = self._write("INSERT INTO commands(name,args,created_at) VALUES(?,?,?)",
                          (name, json.dumps(args), time.time()))
        return cur.lastrowid

    def pending_commands(self) -> list[tuple[int, str, dict]]:
        return [(i, n, json.loads(a)) for i, n, a in self._read(
            "SELECT id,name,args FROM commands WHERE done=0 ORDER BY id")]

    def command(self, cmd_id: int) -> dict | None:
        """One command's state: {"id","name","args","done","ok","message"}, or None."""
        rows = self._read("SELECT id,name,args,done,ok,message FROM commands WHERE id=?",
                          (cmd_id,))
        if not rows:
            return None
        i, n, a, done, ok, msg = rows[0]
        return {"id": i, "name": n, "args": json.loads(a), "done": bool(done),
                "ok": None if ok is None else bool(ok), "message": msg}

    def game_rows(self) -> list[dict]:
        """Every game's bookkeeping, in creation order (for `arena status`)."""
        return [{"game_id": g, "stage": st, "round": r, "status": s, "retries": n,
                 "reason": why}
                for g, st, r, s, n, why in self._read(
                    "SELECT game_id,stage,round,status,retries,reason FROM games ORDER BY seq")]

    def complete_command(self, cmd_id: int, ok: bool, message: str) -> None:
        self._write("UPDATE commands SET done=1, ok=?, message=? WHERE id=?",
                    (1 if ok else 0, message, cmd_id))

    # ---- events
    def log_event(self, kind: str, data: dict) -> None:
        self._write("INSERT INTO events(ts,kind,data) VALUES(?,?,?)",
                    (time.time(), kind, json.dumps(data)))
