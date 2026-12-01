"""Organiser submission checker (PLAN 2.5, brief T11): `arena import` and `arena check`.

    import_submission(src, team_id, name, store, cfg)   zip or folder -> submissions/<team_id>/
    check_team(team_id, store, cfg)                      static rules, snapshot, 2 smoke games
    check_all(store, cfg, parallel)                      the same for every imported team

The checker exists for fairness and to help beginners; the security boundary is the container
plus the supervisor. Still, the import path treats every archive as hostile: no absolute
paths, no `..`, no symlinks, no nested zips, bounded entry count, and uncompressed size is
measured while streaming (headers are never trusted). Copies never follow symlinks.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import sys
import threading
import time
import uuid
import lzma
import zipfile
import zlib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import arena  # noqa: F401  (puts starter_kit/ on sys.path)
from harness.game import ABORTED, GameConfig, clean_bot_text, play_game
from harness.openings import opening_moves
from harness.rules import Finding, check_submission
from harness.transport import InfraError

from arena.store import Store

ROOT = Path(__file__).resolve().parents[1]
RANDOM_BOT = ROOT / "starter_kit" / "bots" / "random_bot"
LOSS_REASONS = frozenset({"illegal_move", "time_forfeit", "invalid_output", "bad_return",
                          "exception", "crash", "startup_failure"})
SKIP_NAMES = frozenset({"__pycache__", "__MACOSX", ".DS_Store", "Thumbs.db", ".git",
                        ".gitignore", ".gitattributes", ".venv", ".vscode", ".idea"})
REMINDER = ("Reminder: the tournament sandbox runs Python 3.12 with no network, no file writes, "
            "512 MB of memory and 1 CPU.")
TEXT_CAP = 12000          # characters of the paste-to-team report
MAX_FINDINGS = 200        # findings listed in a report (the count is always given)
STDERR_LINES = 15
CHUNK = 64 * 1024
_TEAM_ID = re.compile(r"^[a-z0-9-]{1,32}$")
_ILLEGAL = re.compile(r"illegal move '(.*?)' in (.*)$")
_USED = re.compile(r"used ([0-9.]+) s")


class SubmissionError(Exception):
    """The submission can't be imported (unsafe or malformed archive, bad path or team id)."""


# ----------------------------------------------------------------------------- report

@dataclass
class CheckReport:
    team_id: str
    ok: bool
    findings: list[Finding] = field(default_factory=list)
    games: list[dict] = field(default_factory=list)
    snapshot: str | None = None
    sha8: str = ""
    unchecked: bool = False
    error: str = ""                    # infrastructure problem (not the team's fault)

    def to_json(self) -> dict:
        out = {"team_id": self.team_id, "ok": self.ok, "sha8": self.sha8,
               "snapshot": self.snapshot,
               "findings": [{"rule": f.rule, "path": _t(f.path), "line": f.line,
                             "message": _t(f.message), "hint": _t(f.hint)}
                            for f in self.findings[:MAX_FINDINGS]],
               "findings_total": len(self.findings),
               "games": self.games, "checked_at": time.strftime("%Y-%m-%d %H:%M:%S")}
        if self.unchecked:
            out["unchecked"] = True
        if self.error:
            out["error"] = self.error
        return out

    def to_text(self) -> str:
        lines = [f"{'PASS' if self.ok else 'FAIL'}: submission check for team "
                 f"{self.team_id} (code {self.sha8 or 'n/a'})"]
        if self.unchecked:
            lines.append("(dry run: static findings were ignored with --allow-unchecked; "
                         "this submission is NOT admitted to the tournament)")
        if self.error:
            lines.append(f"The check could not finish because of an organiser-side problem "
                         f"(not your fault): {self.error}")
        if self.findings:
            lines.append("")
            lines.append(f"Rule problems ({len(self.findings)}):")
            by_file: dict[str, list[Finding]] = {}
            for f in self.findings[:MAX_FINDINGS]:
                by_file.setdefault(_t(f.path), []).append(f)
            for path, items in by_file.items():
                lines.append(f"  {path}")
                for f in sorted(items, key=lambda f: f.line):
                    where = f"line {f.line}: " if f.line else ""
                    lines.append(f"    {where}{_t(f.message)}")
                    lines.append(f"      fix: {_t(f.hint)}")
            if not self.games:
                lines.append("No games were played. Fix the problems above and resubmit.")
        for g in self.games:
            lines.append("")
            lines.append(f"Game {g['game']}: your bot played {g['color']} "
                         f"({'start position' if g['opening'] == 0 else 'opening ' + str(g['opening'])})"
                         f" -> {g['outcome']} ({g['result'] or '*'}, "
                         f"{g['termination'].replace('_', ' ')}, {g['plies']} plies)")
            if g["detail"]:
                lines.append(f"  {g['detail']}")
            if g["moves_made"]:
                lines.append(f"  your move times: slowest {g['max_move_s']:.2f} s, average "
                             f"{g['avg_move_s']:.3f} s over {g['moves_made']} moves")
            if g["stderr_tail"]:
                lines.append(f"  last lines your bot printed to stderr:")
                lines += ["    " + ln for ln in g["stderr_tail"].splitlines()]
        lines.append("")
        lines.append(REMINDER)
        text = "\n".join(lines)
        if len(text) > TEXT_CAP:
            text = text[:TEXT_CAP] + "\n... (report truncated)"
        return text


# ----------------------------------------------------------------------------- paths

def _dirs(store: Store, cfg: dict) -> tuple[Path, Path]:
    """(submissions dir, results dir)."""
    return Path(cfg["run"]["submissions_dir"]), Path(store.dir)


def _t(text, limit: int = 300) -> str:
    """Team-controlled text (file names end up in findings) as one safe line."""
    return clean_bot_text(text, limit).replace("\n", " ").replace("\t", " ")


def _check_team_id(team_id: str) -> None:
    if not _TEAM_ID.match(team_id or ""):
        raise SubmissionError(f"bad team id {team_id!r}: use 1-32 characters of a-z, 0-9 and -")


# ----------------------------------------------------------------------------- import

def _zip_is_symlink(info: zipfile.ZipInfo) -> bool:
    return stat.S_ISLNK(info.external_attr >> 16)


def _safe_parts(name: str) -> list[str]:
    """Path components of a zip entry, or SubmissionError if it could escape the root."""
    raw = name.replace("\\", "/")
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise SubmissionError(f"zip entry {name!r} has an absolute path")
    parts = [p for p in raw.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise SubmissionError(f"zip entry {name!r} points outside the submission ('..')")
    if any(":" in p or not p.isprintable() or p.endswith((".", " ")) for p in parts):
        raise SubmissionError(f"zip entry {name!r} has an unusable name")
    return parts


def _extract_zip(src: Path, dest: Path, max_files: int, max_bytes: int) -> None:
    try:
        zf = zipfile.ZipFile(src)
    except (zipfile.BadZipFile, OSError) as exc:
        raise SubmissionError(f"{src.name} is not a readable zip file ({exc})") from None
    with zf:
        infos = zf.infolist()
        if len(infos) > 2 * max_files:
            raise SubmissionError(f"zip has {len(infos)} entries (at most {max_files} files)")
        files = 0
        total = 0
        for info in infos:
            parts = _safe_parts(info.filename)
            if _zip_is_symlink(info):
                raise SubmissionError(f"zip entry {info.filename!r} is a symlink")
            if not parts or any(p in SKIP_NAMES for p in parts):
                continue
            if info.is_dir():
                try:
                    (dest.joinpath(*parts)).mkdir(parents=True, exist_ok=True)
                except OSError as exc:
                    raise SubmissionError(f"zip entry {info.filename!r}: {exc}") from None
                continue
            if parts[-1].lower().endswith((".zip", ".jar", ".whl", ".egg")):
                raise SubmissionError(f"zip entry {info.filename!r} is a nested archive")
            files += 1
            if files > max_files:
                raise SubmissionError(f"zip has more than {max_files} files")
            target = dest.joinpath(*parts)
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise SubmissionError(f"zip entry {info.filename!r}: {exc}") from None
            if target.exists():
                raise SubmissionError(f"zip entry {info.filename!r} appears twice")
            try:
                with zf.open(info) as fin, open(target, "xb") as fout:
                    first = True
                    while True:
                        chunk = fin.read(CHUNK)
                        if not chunk:
                            break
                        if first and chunk[:4] == b"PK\x03\x04":
                            raise SubmissionError(
                                f"zip entry {info.filename!r} is a nested zip")
                        first = False
                        total += len(chunk)
                        if total > max_bytes:
                            raise SubmissionError(
                                f"zip unpacks to more than {max_bytes} bytes (limit)")
                        fout.write(chunk)
            except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError,
                    zlib.error, lzma.LZMAError, OSError) as exc:
                raise SubmissionError(f"cannot read zip entry {info.filename!r}: {exc}") from None


def _copy_tree(src: Path, dest: Path, max_files: int, max_bytes: int) -> None:
    """Copy regular files only; a symlink anywhere is refused (never followed)."""
    files = 0
    total = 0
    stack = [(src, dest)]
    while stack:
        s, d = stack.pop()
        d.mkdir(parents=True, exist_ok=True)
        with os.scandir(s) as it:
            entries = sorted(it, key=lambda e: e.name)
        for e in entries:
            if e.name in SKIP_NAMES:
                continue
            if e.is_symlink() or _is_junction(e.path):
                raise SubmissionError(f"{Path(e.path).relative_to(src)} is a symlink")
            if not e.name.isprintable():
                raise SubmissionError(f"{e.name!r} has an unusable name")
            if e.is_dir(follow_symlinks=False):
                stack.append((Path(e.path), d / e.name))
            elif e.is_file(follow_symlinks=False):
                files += 1
                total += e.stat(follow_symlinks=False).st_size
                if files > 4 * max_files or total > 4 * max_bytes:
                    raise SubmissionError("folder is far too large for a submission")
                with open(e.path, "rb") as fin, open(d / e.name, "xb") as fout:
                    shutil.copyfileobj(fin, fout)
            else:
                raise SubmissionError(f"{Path(e.path).relative_to(src)} is not a regular file")


def _is_junction(path) -> bool:
    """NTFS junctions aren't symlinks to os.path.islink but are followed like them."""
    return bool(getattr(os.path, "isjunction", lambda _p: False)(path))


def _unwrap(root: Path) -> Path:
    """A single top-level folder with bot.py in it (and no bot.py at the root) is the root."""
    if (root / "bot.py").exists():
        return root
    entries = [p for p in root.iterdir() if p.name not in SKIP_NAMES]
    if len(entries) == 1 and entries[0].is_dir() and (entries[0] / "bot.py").exists():
        return entries[0]
    return root


def _rmtree(path: Path) -> None:
    """Remove a tree we created, including read-only entries (Windows)."""
    def onerror(func, p, _exc):
        os.chmod(p, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
        func(p)
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=onerror)
    else:                                                     # pragma: no cover
        shutil.rmtree(path, onerror=onerror)


def import_submission(src: str | Path, team_id: str, name: str, store: Store,
                      cfg: dict) -> Path:
    """Copy a zip or folder into submissions/<team_id>/ (replacing the previous copy) and
    register the team. Returns the submission dir. Raises SubmissionError."""
    from arena.tournament import Tournament, TournamentError
    _check_team_id(team_id)
    src = Path(src)
    if src.is_symlink():
        raise SubmissionError(f"{src} is a symlink; pass the real file or folder")
    subs, _ = _dirs(store, cfg)
    subs.mkdir(parents=True, exist_ok=True)
    max_files = cfg["checker"]["max_files"]
    max_bytes = cfg["checker"]["max_total_bytes"]
    tmp = subs / f".incoming-{team_id}-{uuid.uuid4().hex[:8]}"
    tmp.mkdir()
    try:
        if src.is_file():
            if not zipfile.is_zipfile(src):
                raise SubmissionError(f"{src} is neither a folder nor a zip file")
            _extract_zip(src, tmp, max_files, max_bytes)
        elif src.is_dir():
            _copy_tree(src, tmp, max_files, max_bytes)
        else:
            raise SubmissionError(f"{src} not found")
        root = _unwrap(tmp)
        try:
            Tournament(store, cfg).register([(team_id, name)])
        except TournamentError as exc:
            raise SubmissionError(str(exc)) from None
        final = subs / team_id
        old = subs / f".old-{team_id}-{uuid.uuid4().hex[:8]}"
        if final.exists():
            os.replace(final, old)         # a concurrent check never sees a half-deleted dir
        os.replace(root, final)
        if old.exists():
            _rmtree(old)
    finally:
        if tmp.exists():
            _rmtree(tmp)
    store.log_event("import", {"team_id": team_id, "name": name, "source": str(src)})
    return final


# ----------------------------------------------------------------------------- snapshot

def _files(root: Path) -> list[tuple[str, Path]]:
    """(relative posix path, absolute path) of every regular file, sorted; skips junk dirs,
    never follows symlinks."""
    out = []
    for dirpath, dirnames, filenames in os.walk(root):          # followlinks=False
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_NAMES
                             and not os.path.islink(os.path.join(dirpath, d))
                             and not _is_junction(os.path.join(dirpath, d)))
        for fn in filenames:
            p = Path(dirpath) / fn
            if fn in SKIP_NAMES or p.is_symlink() or not p.is_file():
                continue
            out.append((p.relative_to(root).as_posix(), p))
    return sorted(out)


def content_hash(root: str | Path) -> str:
    """sha256 over sorted relative paths and file contents."""
    h = hashlib.sha256()
    for rel, p in _files(Path(root)):
        data = p.read_bytes()
        h.update(rel.encode("utf-8") + b"\0" + str(len(data)).encode() + b"\0" + data)
    return h.hexdigest()


def make_snapshot(src: str | Path, snapshots: Path, prefix: str) -> tuple[Path, str]:
    """Immutable copy at <snapshots>/<prefix>-<sha8>/ (world-readable, read-only).
    Idempotent: an existing snapshot with the same hash is reused."""
    src = Path(src)
    full = content_hash(src)
    sha8 = full[:8]
    dest = snapshots / f"{prefix}-{full[:16]}"
    if dest.is_dir() and content_hash(dest) == full:
        return dest, sha8
    if dest.is_dir():
        raise RuntimeError(f"snapshot {dest} exists with different content")
    snapshots.mkdir(parents=True, exist_ok=True)
    tmp = snapshots / f".tmp-{prefix}-{uuid.uuid4().hex[:8]}"
    try:
        for rel, p in _files(src):
            target = tmp / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, target, follow_symlinks=False)
        tmp.mkdir(exist_ok=True)
        _seal(tmp)
        try:
            os.replace(tmp, dest)
        except OSError:
            if not dest.is_dir():      # lost a race with an identical snapshot: fine
                raise
    finally:
        if tmp.exists():
            _rmtree(tmp)
    return dest, sha8


def _seal(root: Path) -> None:
    """Files 0444, dirs 0555 (a+rX, nothing writable). On Windows only the read-only bit.
    The root itself stays writable until the rename; then it is sealed too."""
    for dirpath, dirnames, filenames in os.walk(root, topdown=False):
        for fn in filenames:
            os.chmod(os.path.join(dirpath, fn), 0o444)
        for d in dirnames:
            if sys.platform != "win32":
                os.chmod(os.path.join(dirpath, d), 0o555)


def _seal_root(root: Path) -> None:
    if sys.platform != "win32":
        os.chmod(root, 0o555)


# ----------------------------------------------------------------------------- smoke test

def _default_factory():
    from arena.sandbox import build
    from arena.scheduler import DockerFactory
    build.ensure_image(allow_build=True)
    return DockerFactory(f"{build.IMAGE_REPO}:{build.current_hash()}")


def _game_cfg(cfg: dict, opening: int, white: str, black: str, game_id: str) -> GameConfig:
    tm = cfg["time"]
    return GameConfig(
        book=tuple(opening_moves(opening)), white_base=tm["base"], white_inc=tm["increment"],
        black_base=tm["base"], black_inc=tm["increment"],
        ply_cap=cfg["checker"]["smoke_ply_cap"], pace=0.0,
        startup_timeout=tm["startup_timeout"], allowance_cap=tm["allowance_cap"],
        wake_allowance=tm["wake_allowance"],
        headers={"Event": "Submission check", "White": white, "Black": black,
                 "GameId": game_id})


def _promotion_hint(uci: str, fen: str) -> str:
    try:
        import chess
        board = chess.Board(fen)
        if len(uci) == 4 and chess.Move.from_uci(uci + "q") in board.legal_moves:
            return " (did you forget the promotion piece? use e.g. e7e8q)"
    except ValueError:
        pass
    return ""


def describe_loss(termination: str, detail: str, own_moves: int, oom: bool) -> str:
    """One plain-words sentence for a loss on the team's side."""
    text = detail.split(": ", 1)[1] if ": " in detail else detail
    move_no = own_moves + 1
    if oom:
        return (f"your bot ran out of memory on move {move_no} (the limit is 512 MB) "
                f"and was stopped")
    if termination == "illegal_move":
        m = _ILLEGAL.search(text)
        if m:
            uci, fen = m.group(1), m.group(2)
            return (f"your bot returned {uci}, which is illegal here{_promotion_hint(uci, fen)}"
                    f"; position: {fen}")
        return f"your bot played an illegal move: {text}"
    if termination == "time_forfeit":
        m = _USED.search(text)
        used = f" (it used {float(m.group(1)):.1f} s)" if m else ""
        return f"your bot ran out of time on move {move_no}{used}"
    if termination == "exception":
        return f"your bot raised an exception on move {move_no}: {text}"
    if termination == "crash":
        return f"your bot crashed on move {move_no}: {text}"
    if termination == "bad_return":
        return f"get_move must return a chess.Move: {text}"
    if termination == "startup_failure":
        return f"your bot failed to start (importing bot.py, 10 s budget): {text}"
    if termination == "invalid_output":
        return f"your bot's process sent something the referee couldn't read: {text}"
    return text


def _smoke_game(n: int, team_color: str, opening: int, team_snap: Path, rnd_snap: Path,
                cfg: dict, factory, cpu: int, run_id: str, team_id: str) -> dict:
    game_id = f"check-{team_id}-g{n}"
    snaps = {"white": team_snap, "black": rnd_snap} if team_color == "white" else \
        {"white": rnd_snap, "black": team_snap}
    names = {team_color: team_id, ("black" if team_color == "white" else "white"): "random_bot"}
    transports = {}
    try:
        for color in ("white", "black"):
            transports[color] = factory(str(snaps[color]), cpu, run_id, game_id, color)
        out = play_game(transports["white"], transports["black"],
                        _game_cfg(cfg, opening, names["white"], names["black"], game_id))
        cleanup_ok = all(getattr(t, "removed", True) for t in transports.values())
    except InfraError as exc:
        return {"game": n, "color": team_color, "opening": opening, "result": None,
                "termination": ABORTED, "outcome": "not played",
                "detail": f"organiser-side problem, not your bot: {exc}"[:500], "plies": 0,
                "moves_made": 0, "max_move_s": 0.0, "avg_move_s": 0.0, "stderr_tail": "",
                "cleanup_ok": False}
    times = [r.elapsed for r in out.records if r.color == team_color]
    loser = {"1-0": "black", "0-1": "white"}.get(out.result or "")
    info = out.exit_info.get(team_color)
    lost_by_fault = out.termination in LOSS_REASONS and loser == team_color
    if out.termination == ABORTED:
        outcome, detail = "not played", f"organiser-side problem, not your bot: {out.detail}"
    elif lost_by_fault:
        outcome = "lost"
        detail = describe_loss(out.termination, out.detail, len(times),
                               bool(info and info.oom_killed))
    else:
        outcome = {None: "draw", team_color: "lost"}.get(loser, "won")
        detail = "" if out.termination == "ply_cap" else out.detail
    tail = ""
    if lost_by_fault and info and info.stderr_tail.strip():
        tail = "\n".join(clean_bot_text(info.stderr_tail, 4000).rstrip()
                         .splitlines()[-STDERR_LINES:])
    return {"game": n, "color": team_color, "opening": opening, "result": out.result,
            "termination": out.termination, "outcome": outcome, "detail": detail[:1500],
            "fault": lost_by_fault, "plies": out.plies, "moves_made": len(times),
            "max_move_s": round(max(times), 4) if times else 0.0,
            "avg_move_s": round(sum(times) / len(times), 4) if times else 0.0,
            "stderr_tail": tail, "cleanup_ok": cleanup_ok}


def check_team(team_id: str, store: Store, cfg: dict, transport_factory=None,
               allow_unchecked: bool = False, cpu: int = 1, sweeper=None) -> CheckReport:
    """Static rules, snapshot, two smoke games vs random_bot; writes results/checks/."""
    _check_team_id(team_id)
    subs, results = _dirs(store, cfg)
    sub = subs / team_id
    ck = cfg["checker"]
    report = CheckReport(team_id, ok=False)
    if not sub.is_dir():
        report.findings = [Finding("NO_SUBMISSION", ".", 0,
                                   "No submission has been imported for this team.",
                                   "Run `python -m arena import <zip|folder> --team "
                                   f"{team_id}` first.")]
        return _finish(report, store, results)
    # Snapshot first, then judge the snapshot: what is checked is exactly what would run.
    snaps = results / "snapshots"
    snap, report.sha8 = make_snapshot(sub, snaps, team_id)
    report.findings = check_submission(snap, extra_allowed=ck["extra_allowed_modules"],
                                       max_total_bytes=ck["max_total_bytes"],
                                       max_files=ck["max_files"])
    if report.findings and not allow_unchecked:
        return _finish(report, store, results)
    report.unchecked = bool(report.findings)
    rnd, _ = make_snapshot(RANDOM_BOT, snaps, "_random_bot")
    for p in (snap, rnd):
        _seal_root(p)
    factory = transport_factory if transport_factory is not None else _default_factory()
    run_id = f"check-{uuid.uuid4().hex[:8]}"
    try:
        report.games = [
            _smoke_game(1, "white", 0, snap, rnd, cfg, factory, cpu, run_id, team_id),
            _smoke_game(2, "black", 10, snap, rnd, cfg, factory, cpu, run_id, team_id),
        ]
    finally:
        if sweeper is not None:
            try:
                sweeper(run_id)
            except InfraError as exc:
                report.error = f"could not remove the check's containers: {exc}"
        elif transport_factory is None:
            from arena.sandbox.docker_transport import sweep
            try:
                sweep(run_id)
            except InfraError as exc:
                report.error = f"could not remove the check's containers: {exc}"
    aborted = [g for g in report.games if g["termination"] == ABORTED]
    if aborted and not report.error:
        report.error = aborted[0]["detail"]
    report.ok = not any(g.get("fault") for g in report.games) and not aborted
    if report.ok and not report.unchecked:     # --allow-unchecked never admits a team
        report.snapshot = str(snap.resolve())
        store.set_snapshot(team_id, report.snapshot)
    return _finish(report, store, results)


def _finish(report: CheckReport, store: Store, results: Path) -> CheckReport:
    checks = results / "checks"
    checks.mkdir(parents=True, exist_ok=True)
    (checks / f"{report.team_id}.json").write_text(json.dumps(report.to_json(), indent=1),
                                                    encoding="utf-8")
    (checks / f"{report.team_id}.txt").write_text(report.to_text() + "\n", encoding="utf-8")
    store.log_event("check", {"team_id": report.team_id, "ok": report.ok, "sha8": report.sha8,
                              "findings": len(report.findings),
                              "games": [(g["termination"], g["outcome"])
                                        for g in report.games],
                              "unchecked": report.unchecked, "error": report.error})
    return report


def check_all(store: Store, cfg: dict, parallel: int = 2, transport_factory=None,
              allow_unchecked: bool = False, team_ids: list[str] | None = None,
              on_report=None, sweeper=None, first_cpu: int = 1) -> list[CheckReport]:
    """Check several teams concurrently, one CPU slot each (CPUs first_cpu..+parallel-1)."""
    from arena.sandbox.cpus import CpuSlots
    subs, _ = _dirs(store, cfg)
    if team_ids is None:
        team_ids = [t.team_id for t in store.teams() if (subs / t.team_id).is_dir()]
    if transport_factory is None and team_ids:
        transport_factory = _default_factory()
        if sweeper is None:
            from arena.sandbox.docker_transport import sweep as sweeper
    slots = CpuSlots(max(1, min(parallel, len(team_ids) or 1)), reserve=first_cpu)
    lock = threading.Lock()

    def one(tid: str) -> CheckReport:
        with lock:
            cpu = slots.acquire()
        try:
            rep = check_team(tid, store, cfg, transport_factory, allow_unchecked, cpu,
                             sweeper=sweeper)
        finally:
            with lock:
                slots.release(cpu)
        if on_report is not None:
            on_report(rep)
        return rep

    with ThreadPoolExecutor(max_workers=len(slots.free()) or 1) as pool:
        return list(pool.map(one, team_ids))
