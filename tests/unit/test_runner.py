"""Real-subprocess tests: SubprocessTransport + runner.py in direct mode (Windows and Linux)."""
from __future__ import annotations

import io
import os
import sys
import time
from pathlib import Path

import chess
import chess.pgn
import pytest

from harness import game as G
from harness.game import GameConfig, play_game
from harness.protocol import MAX_LINE
from harness.transport import InfraError, SubprocessTransport, runner_command

FAKE = Path(__file__).resolve().parent / "fake_bots"
HARNESS = Path(__file__).resolve().parents[2] / "starter_kit" / "harness"
RULE_ENDS = {G.CHECKMATE, G.STALEMATE, G.INSUFFICIENT_MATERIAL, G.THREEFOLD_REPETITION,
             G.FIFTY_MOVES, G.PLY_CAP}

FAST = dict(pace=0.01, ping_count=3, ply_cap=40)


def bot(name: str) -> SubprocessTransport:
    return SubprocessTransport(runner_command(str(FAKE / name)))


def py(code: str) -> SubprocessTransport:
    return SubprocessTransport([sys.executable, "-c", code])


def play(white: str, black: str, **cfg) -> G.GameOutcome:
    return play_game(bot(white), bot(black), GameConfig(**{**FAST, **cfg}))


def assert_legal_pgn(out: G.GameOutcome) -> None:
    game = chess.pgn.read_game(io.StringIO(out.pgn))
    assert not game.errors
    replay = [m.uci() for m in game.mainline_moves()]
    assert replay == out.moves


# --- runner_command ------------------------------------------------------------------

def test_runner_command_shape():
    cmd = runner_command("some/dir")
    assert cmd[0] == sys.executable and cmd[1] == "-u"
    assert Path(cmd[2]) == HARNESS / "runner.py" and Path(cmd[2]).is_absolute()
    assert cmd[3:] == ["--bot", "some/dir"]


# --- SubprocessTransport on plain processes ------------------------------------------

def test_transport_reads_lines_with_timestamps_then_eof():
    t = py("print('{\"t\":\"pong\",\"id\":1}')")
    t.start()
    before = time.perf_counter()
    r = t.recv(10)
    assert r.error is None and r.msg == {"t": "pong", "id": 1}
    assert r.t_recv >= before - 5  # stamped by perf_counter, same clock
    assert t.recv(10).error == "eof"
    assert t.recv(0).error == "eof"  # sticky
    assert t.close().exit_code == 0


def test_transport_oversized_line_then_recovers_at_next_line():
    code = ("import sys; sys.stdout.write('x' * 70000 + '\\n'); "
            "sys.stdout.write('{\"t\":\"pong\",\"id\":2}\\n')")
    t = py(code)
    t.start()
    assert t.recv(10).error == "oversized"
    r = t.recv(10)
    assert r.msg == {"t": "pong", "id": 2}
    t.close()


def test_transport_line_of_exactly_max_line_is_accepted():
    pad = MAX_LINE - 16  # {"t":"x","p":"..."} framing is 16 bytes
    # Binary write: text-mode stdout on Windows turns \n into \r\n (one byte too many).
    code = (f"import sys; sys.stdout.buffer.write(b'{{\"t\":\"x\",\"p\":\"' + b'a' * {pad}"
            f" + b'\"}}\\n')")
    t = py(code)
    t.start()
    r = t.recv(10)
    assert r.error is None and r.msg["t"] == "x"
    t.close()


def test_transport_malformed_line():
    t = py("print('not json')")
    t.start()
    assert t.recv(10).error == "malformed"
    t.close()


def test_transport_unterminated_fragment_at_exit_is_eof():
    t = py("import sys; sys.stdout.write('{\"t\":\"pong\",\"id\":1}')")
    t.start()
    assert t.recv(10).error == "eof"
    t.close()


def test_transport_timeout():
    t = py("import time; time.sleep(30)")
    t.start()
    t0 = time.perf_counter()
    r = t.recv(0.2)
    assert r.error == "timeout"
    assert 0.15 <= time.perf_counter() - t0 < 2.0
    t.kill()
    t.close()


def test_transport_send_stamps_before_write_and_echo_roundtrip():
    code = "import sys\nfor line in sys.stdin: sys.stdout.write(line); sys.stdout.flush()"
    t = py(code)
    t.start()
    t_send = t.send({"t": "ping", "id": 5})
    r = t.recv(10)
    assert r.msg == {"t": "ping", "id": 5}
    assert r.t_recv > t_send
    t.close()


def test_transport_kill_stops_process_and_close_is_prompt():
    t = py("import time; time.sleep(60)")
    t.start()
    t.kill()
    t0 = time.perf_counter()
    info = t.close()
    assert time.perf_counter() - t0 < 2.0
    assert info.exit_code != 0


def test_transport_close_kills_after_grace_period():
    t = py("import time; time.sleep(60)")
    t.start()
    t0 = time.perf_counter()
    info = t.close()
    assert 1.5 <= time.perf_counter() - t0 < 6.0
    assert info.exit_code != 0 and info.oom_killed is False


def test_transport_stderr_first_64k_kept():
    t = py("import sys; sys.stderr.write('a' * 100 + 'b' * 300000); sys.stderr.flush()")
    t.start()
    assert t.recv(10).error == "eof"
    info = t.close()
    assert len(info.stderr_tail) == 65536
    assert info.stderr_tail.startswith("a" * 100 + "b")


def test_transport_send_after_exit_does_not_raise():
    t = py("pass")
    t.start()
    assert t.recv(10).error == "eof"
    for _ in range(3):
        t.send({"t": "quit"})
    t.close()


def test_transport_start_failure_is_infra_error():
    t = SubprocessTransport([str(FAKE / "does-not-exist.exe")])
    with pytest.raises(InfraError):
        t.start()
    assert t.close().exit_code is None


def test_transport_close_is_idempotent():
    t = py("pass")
    t.start()
    assert t.close() is t.close()


# --- runner.py, protocol level --------------------------------------------------------

def test_runner_handshake_ping_go_quit():
    t = bot("greedy")
    t.start()
    t.send({"t": "hello", "v": 1})
    assert t.recv(15).msg == {"t": "ready", "v": 1}
    t.send({"t": "ping", "id": 1})
    assert t.recv(5).msg == {"t": "pong", "id": 1}
    t.send({"t": "go", "id": 2, "fen": chess.STARTING_FEN, "moves": ["e2e4"],
            "time_left": 30.0, "inc": 0.5})
    r = t.recv(5)
    assert r.msg["t"] == "move" and r.msg["id"] == 2
    assert chess.Move.from_uci(r.msg["uci"]) in _board(["e2e4"]).legal_moves
    t.send({"t": "quit"})
    assert t.recv(5).error == "eof"
    assert t.close().exit_code == 0


def _board(moves):
    b = chess.Board()
    for m in moves:
        b.push_uci(m)
    return b


def test_runner_startup_error_has_traceback_tail():
    t = bot("import_error")
    t.start()
    t.send({"t": "hello", "v": 1})
    msg = t.recv(15).msg
    assert msg["t"] == "error" and msg["kind"] == "startup" and msg["id"] is None
    assert "broken at import time" in msg["msg"] and len(msg["msg"]) <= 2000
    t.send({"t": "quit"})
    t.close()


def test_runner_exits_on_stdin_eof():
    t = bot("greedy")
    t.start()
    t.proc.stdin.close()
    assert t.recv(15).error == "eof"
    assert t.close().exit_code == 0


# --- full games ------------------------------------------------------------------------

def test_normal_game_against_random_bot_gives_legal_pgn():
    out = play("greedy", "random_mover")
    assert out.termination in RULE_ENDS
    assert out.result in ("1-0", "0-1", "1/2-1/2")
    assert_legal_pgn(out)
    assert out.exit_info["white"].exit_code == 0 and out.exit_info["black"].exit_code == 0
    assert 0.0 < out.allowance["white"] <= 0.030


def test_printing_10mb_per_move_does_not_break_protocol():
    out = play("printer", "random_mover", ply_cap=12)
    assert out.termination in RULE_ENDS, out.detail
    assert_legal_pgn(out)
    tail = out.exit_info["white"].stderr_tail
    assert 0 < len(tail) <= 65536 and "xxx" in tail


def test_writes_to_real_stdout_never_reach_the_referee():
    out = play("stdout_forger", "random_mover", ply_cap=10)
    assert out.termination in RULE_ENDS, out.detail
    assert '"uci":"a1a8"' in out.exit_info["white"].stderr_tail


@pytest.mark.slow
def test_sleeper_flags_within_deadline_plus_half_second():
    turn_t = {}

    def on_event(e):
        if e["type"] == "turn" and e["color"] == "white":
            turn_t.setdefault("t", time.perf_counter())

    cfg = GameConfig(**{**FAST, "white_base": 1.0})
    w, b = bot("sleeper"), bot("random_mover")
    out = play_game(w, b, cfg, on_event=on_event)
    done = time.perf_counter()
    assert (out.result, out.termination) == ("0-1", "time_forfeit")
    deadline = 1.0 + out.allowance["white"]
    assert done - turn_t["t"] <= deadline + 0.5, done - turn_t["t"]


def test_exception_in_get_move():
    out = play("crasher", "random_mover")
    assert (out.result, out.termination) == ("0-1", "exception")
    assert "crasher bot always fails" in out.detail and "RuntimeError" in out.detail


def test_os_exit_is_crash():
    out = play("random_mover", "exiter")
    assert (out.result, out.termination) == ("1-0", "crash")
    assert out.exit_info["black"].exit_code == 3


def test_import_error_is_startup_failure():
    out = play("import_error", "random_mover")
    assert (out.result, out.termination) == ("0-1", "startup_failure")
    assert "broken at import time" in out.detail


def test_missing_get_move_is_startup_failure():
    out = play("random_mover", "no_get_move")
    assert (out.result, out.termination) == ("1-0", "startup_failure")
    assert "get_move" in out.detail


def test_bad_return():
    out = play("bad_return", "random_mover")
    assert (out.result, out.termination) == ("0-1", "bad_return")


def test_illegal_move():
    out = play("illegal", "random_mover")
    assert (out.result, out.termination) == ("0-1", "illegal_move")
    assert "a1a8" in out.detail


def test_direct_mode_unsolicited_line_is_invalid_output():
    out = play("double", "random_mover")
    assert (out.result, out.termination) == ("0-1", "invalid_output")


# --- runner internals ------------------------------------------------------------------

def test_capped_sink_writes_through_then_drops_silently(tmp_path):
    from harness.runner import CappedSink

    with open(tmp_path / "out", "w+b") as f:
        sink = CappedSink(f.fileno(), cap=100)
        assert sink.write("a" * 60) == 60
        assert sink.write("b" * 60) == 60      # only 40 fit; still reports success
        assert sink.write("c") == 1
        assert sink.buffer.write(b"d") == 1    # the binary view shares the budget
        sink.flush()
        f.seek(0)
        assert f.read() == b"a" * 60 + b"b" * 40


def test_capped_sink_is_text_stream_like(tmp_path):
    from harness.runner import CappedSink

    with open(tmp_path / "out", "w+b") as f:
        sink = CappedSink(f.fileno(), cap=1000)
        print("héllo", 3, file=sink)
        assert sink.isatty() is False and sink.writable()
        assert sink.encoding.lower().replace("-", "") == "utf8"
        f.seek(0)
        assert f.read() == "héllo 3\n".encode()


# --- fix round ---------------------------------------------------------------------------

class _RecordingWriter:
    """Wraps proc.stdin and records perf_counter() at the moment write() is called."""

    def __init__(self, inner):
        self.inner = inner
        self.write_times: list[float] = []

    def write(self, data):
        self.write_times.append(time.perf_counter())
        return self.inner.write(data)

    def flush(self):
        return self.inner.flush()

    def close(self):
        return self.inner.close()


def test_send_stamps_t_send_before_the_write_r1():
    t = py("import sys\nfor line in sys.stdin: sys.stdout.write(line); sys.stdout.flush()")
    t.start()
    rec = _RecordingWriter(t.proc.stdin)
    t.proc.stdin = rec
    t_send = t.send({"t": "ping", "id": 1})
    assert len(rec.write_times) == 1
    assert t_send <= rec.write_times[0]
    t.recv(10)
    t.close()


def test_exception_text_with_surrogate_ansi_and_nul_is_sanitised():
    out = play("nasty_exception", "random_mover")
    assert out.termination == "exception"
    out.detail.encode("utf-8")
    assert "\x1b" not in out.detail and "\x00" not in out.detail
    assert "pwned" in out.detail


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX")
def test_close_killpgs_the_group_before_reaping_the_leader(monkeypatch):
    import harness.transport as tr

    t = py("import time; time.sleep(60)")
    t.start()
    pid = t.pid
    seen = []
    real = os.killpg

    def spy(pgid, sig):
        if pgid == pid:
            seen.append(os.path.exists(f"/proc/{pid}"))   # leader still unreaped (zombie)?
        return real(pgid, sig)

    monkeypatch.setattr(tr.os, "killpg", spy)
    t.close()
    assert seen and all(seen), seen


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX")
def test_close_kills_stragglers_left_in_the_group():
    code = ("import subprocess, sys, time\n"
            "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            "print('{\"t\":\"pong\",\"id\":' + str(p.pid) + '}', flush=True)\n")
    t = py(code)
    t.start()
    straggler = t.recv(10).msg["id"]
    t.close()
    deadline = time.monotonic() + 3
    while os.path.exists(f"/proc/{straggler}") and time.monotonic() < deadline:
        time.sleep(0.02)
    stat = Path(f"/proc/{straggler}/stat")
    assert not stat.exists() or stat.read_text().rsplit(")", 1)[1].split()[0] == "Z"


# --- runtime audit hook (sandbox layer in the bot process) ------------------------------

BLOCKED = "blocked by arena sandbox"


def _blocked(out, event: str | None = None):
    assert BLOCKED in out.detail, out.detail
    if event:
        assert f"{BLOCKED}: {event}" in out.detail, out.detail
    out.detail.encode("utf-8")


@pytest.mark.parametrize("name, event", [
    ("sb_exec", "compile"),
    ("sb_eval", "compile"),
    ("sb_getframe", "sys._getframe"),
    ("sb_gi_frame", "object.__getattr__"),
    ("sb_import_trick", None),           # "import" (ctypes not loaded) or "ctypes.dlopen"
    ("sb_open_write", "open"),
])
def test_sandbox_blocks_mid_game(name, event):
    out = play(name, "random_mover")
    assert (out.result, out.termination) == ("0-1", "exception"), out.detail
    _blocked(out, event)


def test_sandbox_blocks_thread_start():
    # 3.12 raises _thread.start_new_thread, 3.13+ _thread.start_joinable_thread
    out = play("sb_thread", "random_mover")
    assert out.termination == "exception", out.detail
    _blocked(out, "_thread.start_")


def test_sandbox_blocks_singledispatch_string_annotation():
    # If the eval of "(int)" ran, register() would succeed and the game would go on.
    out = play("sb_singledispatch", "random_mover")
    assert out.termination == "exception", out.detail
    if sys.version_info < (3, 14):
        _blocked(out)
    else:   # 3.14's annotationlib swallows the hook's RuntimeError in FORWARDREF mode
        assert BLOCKED in out.detail or "unresolved forward reference" in out.detail


def test_sandbox_blocks_forwardref_evaluation():
    out = play("sb_forwardref", "random_mover")
    assert out.termination == "exception", out.detail
    _blocked(out)


def test_sandbox_open_write_creates_no_file():
    probe = Path.cwd() / "sandbox_write_probe.txt"
    try:
        out = play("sb_open_write", "random_mover")
        assert out.termination == "exception"
        assert not probe.exists()
    finally:
        if probe.exists():
            probe.unlink()


def test_sandbox_blocks_socket_import_at_module_level():
    out = play("sb_socket_import", "random_mover")
    assert (out.result, out.termination) == ("0-1", "startup_failure"), out.detail
    _blocked(out, "import")


def test_sandbox_survives_spoofing_and_cannot_be_removed():
    out = play("sb_spoof", "random_mover")
    assert out.termination == "exception", out.detail
    _blocked(out, "compile")
    assert "bot-controlled str" not in out.detail


def test_sandbox_allows_lazy_chess_pgn_import_mid_game():
    out = play("sb_lazy_pgn", "random_mover", ply_cap=8)
    assert out.termination in RULE_ENDS, out.detail


def test_sandbox_allows_minimax_bot_with_dataclass_namedtuple_and_own_module():
    out = play("sb_minimax", "greedy", ply_cap=10)
    assert out.termination in RULE_ENDS, out.detail
    assert_legal_pgn(out)
