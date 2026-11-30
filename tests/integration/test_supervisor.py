"""supervisor.py end-to-end (Linux only; run in WSL). The supervisor runs without Docker here."""
from __future__ import annotations

import io
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import chess
import chess.pgn
import pytest

from harness import game as G
from harness.game import GameConfig, play_game
from harness.transport import SubprocessTransport

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="supervisor is Linux-only")

ROOT = Path(__file__).resolve().parents[2]
HARNESS = ROOT / "starter_kit" / "harness"
FAKE = ROOT / "tests" / "unit" / "fake_bots"
SUPERVISOR = HARNESS / "supervisor.py"
RULE_ENDS = {G.CHECKMATE, G.STALEMATE, G.INSUFFICIENT_MATERIAL, G.THREEFOLD_REPETITION,
             G.FIFTY_MOVES, G.PLY_CAP}
FAST = dict(pace=0.01, ping_count=3, ply_cap=30)
# Hostile fake bots echo int(time_left) as the go id (they cannot read the real one).
GO1 = {"t": "go", "id": 30, "fen": chess.STARTING_FEN, "moves": [], "time_left": 30.0, "inc": 0.0}


def sup(name: str) -> SubprocessTransport:
    return SubprocessTransport([sys.executable, "-u", str(SUPERVISOR), "--bot", str(FAKE / name),
                                "--runner", str(HARNESS / "runner.py")])


# --- /proc helpers ------------------------------------------------------------------------

def _stat(pid: int) -> list[str] | None:
    try:
        raw = Path(f"/proc/{pid}/stat").read_text()
    except (FileNotFoundError, ProcessLookupError):
        return None
    return raw[raw.rindex(")") + 2:].split()   # fields from #3 (state) onwards


def _all_pids() -> list[int]:
    return [int(p) for p in os.listdir("/proc") if p.isdigit()]


def children(pid: int) -> list[int]:
    out = []
    for p in _all_pids():
        st = _stat(p)
        if st and int(st[1]) == pid:   # field 4: ppid
            out.append(p)
    return out


def group_members(pgid: int) -> list[int]:
    out = []
    for p in _all_pids():
        st = _stat(p)
        if st and int(st[2]) == pgid and st[0] != "Z":   # field 5: pgrp
            out.append(p)
    return out


def group_cpu(pgid: int) -> float:
    """utime + stime (fields 14, 15) summed over the process group, in seconds."""
    ticks = 0
    for p in group_members(pgid):
        st = _stat(p)
        if st:
            ticks += int(st[11]) + int(st[12])
    return ticks / os.sysconf("SC_CLK_TCK")


def state(pid: int) -> str | None:
    st = _stat(pid)
    return st[0] if st else None


def handshake(t: SubprocessTransport) -> int:
    t.start()
    t.send({"t": "hello", "v": 1})
    assert t.recv(20).msg == {"t": "ready", "v": 1}
    kids = children(t.pid)
    assert len(kids) == 1
    return kids[0]


def wait_for(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


# --- tests --------------------------------------------------------------------------------

def test_full_game_through_supervisor():
    out = play_game(sup("greedy"), sup("random_mover"), GameConfig(**FAST))
    assert out.termination in RULE_ENDS, out.detail
    game = chess.pgn.read_game(io.StringIO(out.pgn))
    assert [m.uci() for m in game.mainline_moves()] == out.moves
    assert out.exit_info["white"].exit_code == 0 and out.exit_info["black"].exit_code == 0


def test_ping_answered_by_supervisor_and_child_spawned_once_at_hello():
    t = sup("greedy")
    t.start()
    t.send({"t": "ping", "id": 1})
    assert t.recv(10).msg == {"t": "pong", "id": 1}
    assert children(t.pid) == []                      # nothing spawned before hello
    t.send({"t": "hello", "v": 1})
    assert t.recv(20).msg == {"t": "ready", "v": 1}
    kids = children(t.pid)
    assert len(kids) == 1
    child = kids[0]
    assert wait_for(lambda: state(child) == "T")      # stopped after ready, until first go
    assert int(_stat(child)[2]) == child              # own process group
    for i, moves in enumerate([[], ["e2e4", "e7e5"]]):
        t.send({**GO1, "id": 10 + i, "moves": moves})
        assert t.recv(10).msg["t"] == "move"
        assert wait_for(lambda: state(child) == "T")
    assert children(t.pid) == [child]                 # still the same single child
    assert len(os.listdir(f"/proc/{t.pid}/task")) == 1  # supervisor is single-threaded
    t.send({"t": "quit"})
    assert t.close().exit_code == 0


def test_early_reply_ponderer_is_frozen_during_opponent_turn():
    t = sup("ponderer")
    child = handshake(t)
    pgid = int(_stat(child)[2])
    t.send(GO1)
    r = t.recv(10)
    assert r.msg["t"] == "move" and r.msg["id"] == 30
    assert wait_for(lambda: state(child) == "T")
    cpu0 = group_cpu(pgid)
    time.sleep(1.0)                                   # the opponent's turn
    cpu1 = group_cpu(pgid)
    assert cpu1 - cpu0 <= 0.010, f"ponderer used {cpu1 - cpu0:.3f} s while it should be frozen"
    # Control: once SIGCONTed by its next go, the same process really does burn CPU.
    t.send({**GO1, "id": 7})
    time.sleep(0.5)
    assert group_cpu(pgid) - cpu1 >= 0.2
    t.send({"t": "quit"})
    assert t.close().exit_code == 0
    assert wait_for(lambda: state(child) is None)


def test_unsolicited_line_from_child_in_a_game_is_invalid_output():
    out = play_game(sup("double"), sup("random_mover"), GameConfig(**FAST))
    assert (out.result, out.termination) == ("0-1", "invalid_output"), out.detail


def test_unsolicited_line_answers_next_go_with_crash_error():
    t = sup("double_one_write")
    child = handshake(t)
    t.send(GO1)
    assert t.recv(10).msg["id"] == 30
    t.send({**GO1, "id": 7, "moves": ["a2a3"]})
    assert t.recv(10).msg == {"t": "error", "id": 7, "kind": "crash",
                              "msg": "invalid output: unsolicited"}
    assert wait_for(lambda: state(child) is None)     # the faulty child was killed and reaped
    t.send({"t": "quit"})
    assert t.close().exit_code == 0


def test_malformed_child_output_is_never_forwarded():
    t = sup("garbage")
    handshake(t)
    t.send(GO1)
    assert t.recv(10).msg == {"t": "error", "id": 30, "kind": "crash",
                              "msg": "invalid output: malformed"}
    t.send({"t": "quit"})
    assert t.close().exit_code == 0


def test_oversized_child_output_is_never_forwarded():
    t = sup("oversized_writer")
    handshake(t)
    t.send(GO1)
    assert t.recv(10).msg == {"t": "error", "id": 30, "kind": "crash",
                              "msg": "invalid output: oversized"}
    t.send({"t": "quit"})
    assert t.close().exit_code == 0


def test_supervisor_invalid_output_maps_to_invalid_output_termination():
    out = play_game(sup("garbage"), sup("random_mover"), GameConfig(**FAST))
    assert (out.result, out.termination) == ("0-1", "invalid_output")


def test_child_exit_during_turn_is_crash_with_exit_code():
    t = sup("exiter")
    handshake(t)
    t.send(GO1)
    msg = t.recv(10).msg
    assert (msg["t"], msg["id"], msg["kind"]) == ("error", 30, "crash")
    assert "code 3" in msg["msg"]
    t.send({"t": "quit"})
    assert t.close().exit_code == 0


def test_child_exit_during_startup_is_startup_error():
    t = sup("exit_at_import")
    t.start()
    t.send({"t": "hello", "v": 1})
    msg = t.recv(20).msg
    assert (msg["t"], msg["id"], msg["kind"]) == ("error", None, "startup")
    assert "code 5" in msg["msg"]
    t.send({"t": "quit"})
    assert t.close().exit_code == 0


def test_import_error_through_supervisor_is_startup_failure():
    out = play_game(sup("import_error"), sup("random_mover"), GameConfig(**FAST))
    assert (out.result, out.termination) == ("0-1", "startup_failure")
    assert "broken at import time" in out.detail


def test_stdout_flood_from_child_does_not_block():
    t0 = time.monotonic()
    out = play_game(sup("flooder"), sup("random_mover"), GameConfig(**{**FAST, "ply_cap": 10}))
    assert out.termination in RULE_ENDS, out.detail
    assert time.monotonic() - t0 < 60
    tail = out.exit_info["white"].stderr_tail
    assert "yyyy" in tail and len(tail) <= 2 * 65536


def test_quit_leaves_no_processes_behind():
    t = sup("greedy")
    child = handshake(t)
    pgid = int(_stat(child)[2])
    t.send({"t": "quit"})
    assert t.close().exit_code == 0
    assert state(t.pid) is None
    assert state(child) is None
    assert group_members(pgid) == []


def test_quit_kills_a_child_that_ignores_sigterm():
    t = sup("ponderer")   # busy loop; SIGTERM is default-fatal, so also check the timing
    child = handshake(t)
    t.send(GO1)
    assert t.recv(10).msg["t"] == "move"
    t0 = time.monotonic()
    t.send({"t": "quit"})
    assert t.close().exit_code == 0
    assert time.monotonic() - t0 < 3.0
    assert state(child) is None


def test_hard_kill_of_supervisor_takes_the_stopped_child_with_it():
    # The referee SIGKILLs the supervisor on timeouts and invalid output; the child lives in
    # its own session, so only PR_SET_PDEATHSIG stops it from lingering, stopped, forever.
    t = sup("greedy")
    child = handshake(t)
    assert wait_for(lambda: state(child) == "T")
    t.kill()
    t.close()
    assert wait_for(lambda: state(child) is None, timeout=3.0)


def test_referee_garbage_makes_supervisor_exit_2():
    t = sup("greedy")
    t.start()
    t.proc.stdin.write(b"definitely not json\n")
    t.proc.stdin.flush()
    assert t.recv(10).error == "eof"
    assert t.close().exit_code == 2


def test_referee_eof_shuts_down_cleanly():
    t = sup("greedy")
    child = handshake(t)
    t.proc.stdin.close()
    assert t.recv(10).error == "eof"
    assert t.close().exit_code == 0
    assert state(child) is None


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() != 0 or not shutil.which("setpriv"),
                    reason="needs root + setpriv to run the supervisor as an unprivileged user")
def test_supervisor_is_not_dumpable():
    # /proc/<pid>/ files of a non-dumpable process are owned by root, so a same-uid bot can't
    # open /proc/<supervisor>/fd/1 or ptrace it. Run as `nobody` with the system Python
    # (stdlib only is needed before hello).
    py = "/usr/bin/python3"
    base = ["setpriv", "--reuid=65534", "--regid=65534", "--clear-groups"]
    ctl = subprocess.Popen(base + [py, "-c", "import time; time.sleep(30)"])
    t = SubprocessTransport(base + [py, "-u", str(SUPERVISOR), "--bot", str(FAKE / "greedy")])
    try:
        t.start()
        t.send({"t": "ping", "id": 1})
        assert t.recv(10).msg == {"t": "pong", "id": 1}
        assert wait_for(lambda: os.stat(f"/proc/{ctl.pid}/fd").st_uid == 65534)
        assert os.stat(f"/proc/{t.pid}/fd").st_uid == 0
        assert "PR_SET_DUMPABLE" not in t.stderr_text()
    finally:
        ctl.kill()
        ctl.wait()
        t.send({"t": "quit"})
        t.close()


# --- fix round: supervisor as PID 1 (no init) ---------------------------------------------

def _sig_mask(pid: int, field: str) -> int:
    for line in Path(f"/proc/{pid}/status").read_text().splitlines():
        if line.startswith(field + ":"):
            return int(line.split()[1], 16)
    raise KeyError(field)


def _bit(sig) -> int:
    return 1 << (int(sig) - 1)


def test_sigint_does_not_kill_supervisor_and_child_gets_default_handlers():
    t = sup("greedy")
    child = handshake(t)
    os.kill(t.pid, signal.SIGINT)
    time.sleep(0.2)
    t.send({"t": "ping", "id": 2})
    assert t.recv(5).msg == {"t": "pong", "id": 2}
    assert state(child) == "T"
    assert _sig_mask(t.pid, "SigIgn") & _bit(signal.SIGINT)
    assert not _sig_mask(child, "SigIgn") & (_bit(signal.SIGINT) | _bit(signal.SIGTERM))
    t.send({"t": "quit"})
    assert t.close().exit_code == 0


def test_sigterm_shuts_down_cleanly_with_a_frozen_child():
    t = sup("ponderer")
    child = handshake(t)
    t.send(GO1)
    assert t.recv(10).msg["t"] == "move"
    assert wait_for(lambda: state(child) == "T")
    t0 = time.monotonic()
    os.kill(t.pid, signal.SIGTERM)
    assert t.recv(5).error == "eof"
    assert t.close().exit_code == 0
    assert time.monotonic() - t0 < 3.0
    assert state(child) is None and group_members(child) == []


def test_sigterm_before_hello_exits_0():
    t = sup("greedy")
    t.start()
    t.send({"t": "ping", "id": 1})
    assert t.recv(10).msg == {"t": "pong", "id": 1}
    os.kill(t.pid, signal.SIGTERM)
    assert t.recv(5).error == "eof"
    assert t.close().exit_code == 0


def test_require_nondumpable_exits_3_before_reading_input_when_prctl_fails(monkeypatch, capfd):
    from harness import supervisor as S

    monkeypatch.setattr(S, "_prctl", lambda option, arg: -1)
    assert S.main(["--bot", str(FAKE / "greedy"), "--require-nondumpable"]) == 3
    err = capfd.readouterr().err
    assert "FATAL" in err and "PR_SET_DUMPABLE" in err


def test_require_nondumpable_exits_3_when_pdeathsig_is_unavailable(monkeypatch, capfd):
    from harness import supervisor as S

    monkeypatch.setattr(S, "_prctl", lambda option, arg: 0 if option == S.PR_SET_DUMPABLE else -1)
    assert S.main(["--bot", str(FAKE / "greedy"), "--require-nondumpable"]) == 3
    assert "PR_SET_PDEATHSIG" in capfd.readouterr().err


def test_without_require_flag_prctl_failure_is_only_logged(monkeypatch, capfd):
    from harness import supervisor as S

    monkeypatch.setattr(S, "_prctl", lambda option, arg: -1)
    assert S.harden(require=False) is True
    assert S.harden(require=True) is False
    err = capfd.readouterr().err
    assert "continuing" in err and "FATAL" in err


def test_require_nondumpable_flag_works_when_prctl_succeeds():
    t = SubprocessTransport([sys.executable, "-u", str(SUPERVISOR), "--bot", str(FAKE / "greedy"),
                             "--require-nondumpable"])
    child = handshake(t)
    t.send(GO1)
    assert t.recv(10).msg["t"] == "move"
    t.send({"t": "quit"})
    assert t.close().exit_code == 0
    assert state(child) is None


def test_isolated_mode_supervisor_runs_child_isolated_too():
    t = SubprocessTransport([sys.executable, "-I", str(SUPERVISOR), "--bot", str(FAKE / "greedy")])
    child = handshake(t)
    argv = Path(f"/proc/{child}/cmdline").read_bytes().split(b"\0")
    assert b"-I" in argv
    t.send(GO1)
    assert t.recv(10).msg["t"] == "move"
    t.send({"t": "quit"})
    assert t.close().exit_code == 0


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() != 0 or not shutil.which("unshare"),
                    reason="needs root + unshare for a private pid namespace")
def test_supervisor_as_pid_1_plays_and_honours_sigterm():
    # `unshare --pid --fork` makes the supervisor PID 1 of a fresh pid namespace, as in the
    # container (no init). PID 1 only receives signals it has a handler for.
    cmd = ["unshare", "--pid", "--fork", "--kill-child", sys.executable, "-I", str(SUPERVISOR),
           "--bot", str(FAKE / "greedy"), "--require-nondumpable"]
    out = play_game(SubprocessTransport(cmd), sup("random_mover"), GameConfig(**FAST))
    assert out.termination in RULE_ENDS, out.detail
    assert out.exit_info["white"].exit_code == 0

    t = SubprocessTransport(cmd)
    t.start()
    t.send({"t": "hello", "v": 1})
    assert t.recv(20).msg == {"t": "ready", "v": 1}
    (pid1,) = children(t.pid)                         # host pid of the namespace's PID 1
    assert Path(f"/proc/{pid1}/status").read_text().count("NSpid:") == 1
    nspid = [l for l in Path(f"/proc/{pid1}/status").read_text().splitlines()
             if l.startswith("NSpid:")][0].split()
    assert nspid[-1] == "1"
    (child,) = children(pid1)
    os.kill(pid1, signal.SIGTERM)
    assert t.recv(5).error == "eof"
    assert t.close().exit_code == 0
    assert state(pid1) is None and state(child) is None


# --- runtime audit hook in child mode (through the supervisor) -----------------------------

@pytest.mark.parametrize("name, termination", [
    ("sb_exec", "exception"),
    ("sb_getframe", "exception"),
    ("sb_gi_frame", "exception"),
    ("sb_thread", "exception"),
    ("sb_import_trick", "exception"),
    ("sb_spoof", "exception"),
    ("sb_socket_import", "startup_failure"),
])
def test_sandbox_blocks_in_child_mode(name, termination):
    out = play_game(sup(name), sup("random_mover"), GameConfig(**FAST))
    assert (out.result, out.termination) == ("0-1", termination), out.detail
    assert "blocked by arena sandbox" in out.detail


@pytest.mark.parametrize("name", ["sb_minimax", "sb_lazy_pgn"])
def test_sandbox_allows_legit_bots_in_child_mode_under_isolated_python(name):
    white = SubprocessTransport([sys.executable, "-I", str(SUPERVISOR), "--bot", str(FAKE / name),
                                 "--require-nondumpable"])
    out = play_game(white, sup("greedy"), GameConfig(**{**FAST, "ply_cap": 10}))
    assert out.termination in RULE_ENDS, out.detail


# --- T01b: hardened audit hook in child mode ------------------------------------------------

@pytest.mark.parametrize("name, event", [
    ("sb_tamper_globals", "compile"),
    ("sb_tamper_builtins", "open"),
    ("sb_ospath", "import"),
    ("sb_namedtuple_sys", "compile"),
    ("sb_createfn", "compile"),
    ("sb_dataclass_field_prop", "compile"),
    ("sb_copylaunder", "import"),
    ("sb_shadow_stdlib", "import"),
])
def test_hardened_hook_blocks_in_child_mode(name, event):
    probe = FAKE / "sb_tamper_builtins" / "tamper_builtins_probe.txt"
    try:
        out = play_game(sup(name), sup("random_mover"), GameConfig(**FAST))
        assert (out.result, out.termination) == ("0-1", "exception"), out.detail
        assert "PWNED" not in out.detail, out.detail
        assert f"blocked by arena sandbox: {event}" in out.detail, out.detail
        assert not probe.exists()
    finally:
        if probe.exists():
            probe.unlink()


def test_hardened_hook_gc_finalizer_gets_nothing_in_child_mode():
    out = play_game(sup("sb_reentrancy"), sup("random_mover"), GameConfig(**FAST))
    assert out.termination == "exception", out.detail
    assert "PWNED" not in out.detail and "partial" not in out.detail
    assert "held" in out.detail


@pytest.mark.parametrize("name", ["sb_legit", "sb_legit2"])
def test_hardened_hook_allows_legit_bots_in_child_mode_under_isolated_python(name):
    white = SubprocessTransport([sys.executable, "-I", str(SUPERVISOR), "--bot", str(FAKE / name),
                                 "--require-nondumpable"])
    out = play_game(white, sup("random_mover"), GameConfig(**{**FAST, "ply_cap": 12}))
    assert out.termination in RULE_ENDS, out.detail
