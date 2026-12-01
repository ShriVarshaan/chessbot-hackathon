"""Game loop tests (PROTOCOL §4) with a scripted transport and a fake clock: no real sleeping."""
from __future__ import annotations

import io
from dataclasses import dataclass
from typing import Callable

import chess
import chess.pgn
import pytest

from harness import game as G
from harness.game import GameConfig, play_game
from harness.transport import ExitInfo, InfraError, Received, Transport

START_FEN = chess.STARTING_FEN


# --- test doubles ---------------------------------------------------------------

class FakeClock:
    def __init__(self, t: float = 1000.0):
        self.t = t
        self.sleeps: list[float] = []

    def now(self) -> float:
        return self.t

    def sleep(self, dt: float) -> None:
        self.sleeps.append(dt)
        self.t += max(0.0, dt)


@dataclass
class Mv:
    """Reply `move` with the go's id after `dt` seconds. late=True: delivered even past recv's timeout."""
    uci: str
    dt: float = 0.1
    late: bool = False


@dataclass
class Raw:
    """Reply an arbitrary message (dict, or callable(go_id) -> dict) after `dt` seconds."""
    msg: dict | Callable[[int | None], dict]
    dt: float = 0.1


@dataclass
class Err:
    """Transport-level receive error ("eof", "oversized", "malformed") after `dt` seconds."""
    error: str
    dt: float = 0.1


SILENT = "silent"


@dataclass
class _Item:
    t_recv: float
    msg: dict | None
    error: str | None
    late: bool = False


class ScriptedTransport(Transport):
    """Implements the Transport ABC; replies come from a script, time from a FakeClock."""

    def __init__(self, name, clock, moves=(), hello=None, pong_dts=None, start_error=None,
                 log=None, send_error_on=None):
        self.name = name
        self.clock = clock
        self.moves = list(moves)
        self.hello = hello if hello is not None else Raw({"t": "ready", "v": 1}, dt=0.2)
        self.pong_dts = list(pong_dts) if pong_dts is not None else None
        self.start_error = start_error
        self.send_error_on = send_error_on
        self.log = log if log is not None else []
        self.queue: list[_Item] = []
        self.sent: list[tuple[float, dict]] = []
        self.recv_timeouts: list[float] = []
        self.started = self.killed = self.closed = False
        self.go_count = 0
        self.ping_count = 0
        self.eof = False

    # Transport API
    def start(self):
        if self.start_error:
            raise self.start_error
        self.started = True

    def send(self, msg):
        t = self.clock.now()
        if self.send_error_on and msg["t"] == self.send_error_on:
            raise InfraError("docker went away")
        self.sent.append((t, msg))
        self.log.append((self.name, msg["t"], t, msg))
        if msg["t"] == "hello":
            self._queue_spec(self.hello, t, None)
        elif msg["t"] == "ping":
            dt = 0.005 if self.pong_dts is None else self.pong_dts[self.ping_count]
            self.ping_count += 1
            if dt != SILENT:
                self._push(t + dt, {"t": "pong", "id": msg["id"]}, None)
        elif msg["t"] == "go":
            spec = self.moves[self.go_count] if self.go_count < len(self.moves) else SILENT
            self.go_count += 1
            specs = spec if isinstance(spec, tuple) else (spec,)
            for s in specs:
                self._queue_spec(s, t, msg["id"])
        return t

    def recv(self, timeout):
        self.recv_timeouts.append(timeout)
        now = self.clock.now()
        if self.queue:
            item = self.queue[0]
            if item.late or item.t_recv <= now + timeout:
                self.queue.pop(0)
                self.clock.t = max(now, item.t_recv)
                if item.error == "eof":
                    self.eof = True
                return Received(item.msg, item.t_recv, item.error)
        if self.eof:
            return Received(None, now, "eof")
        self.clock.t = now + max(0.0, timeout)
        return Received(None, self.clock.now(), "timeout")

    def kill(self):
        self.killed = True

    def close(self):
        self.closed = True
        return ExitInfo(0, False, f"stderr of {self.name}")

    # helpers
    def _push(self, t_recv, msg, error, late=False):
        self.queue.append(_Item(t_recv, msg, error, late))
        self.queue.sort(key=lambda i: i.t_recv)

    def _queue_spec(self, spec, t, go_id):
        if spec == SILENT:
            return
        if isinstance(spec, str):
            spec = Mv(spec)
        if isinstance(spec, Mv):
            self._push(t + spec.dt, {"t": "move", "id": go_id, "uci": spec.uci}, None, spec.late)
        elif isinstance(spec, Raw):
            msg = spec.msg(go_id) if callable(spec.msg) else spec.msg
            self._push(t + spec.dt, msg, None)
        elif isinstance(spec, Err):
            self._push(t + spec.dt, None, spec.error)
        else:
            raise TypeError(spec)

    def gos(self):
        return [(t, m) for t, m in self.sent if m["t"] == "go"]


def run(white_moves=(), black_moves=(), cfg=None, white_kw=None, black_kw=None, clock=None):
    clock = clock or FakeClock()
    log: list = []
    w = ScriptedTransport("white", clock, white_moves, log=log, **(white_kw or {}))
    b = ScriptedTransport("black", clock, black_moves, log=log, **(black_kw or {}))
    events: list[dict] = []
    out = play_game(w, b, cfg or GameConfig(), on_event=events.append,
                    now=clock.now, sleep=clock.sleep)
    return out, w, b, events, clock


def err(kind, msg="boom"):
    return Raw(lambda i: {"t": "error", "id": i, "kind": kind, "msg": msg})


SCHOLAR_W = ["e2e4", "f1c4", "d1h5", "h5f7"]
SCHOLAR_B = ["e7e5", "b8c6", "g8f6"]

STALEMATE = ("e2e3 a7a5 d1h5 a8a6 h5a5 h7h5 h2h4 a6h6 a5c7 f7f6 c7d7 e8f7 d7b7 d8d3 "
             "b7b8 d3h7 b8c8 f7g6 c8e6").split()
INSUFFICIENT = ("g2g4 d7d5 a2a3 c8g4 b2b4 g4e2 g1e2 b7b6 a1a2 g8h6 e2g1 a7a6 f1a6 b8a6 f2f4 "
                "e7e5 f4e5 a6b4 a3b4 f8b4 a2a8 b4d2 c1d2 d8a8 d1h5 e8d7 h5f7 d7c6 f7d5 c6d5 "
                "d2h6 d5e5 h6g7 e5d6 g7h8 a8h8 c2c4 h8f8 g1f3 f8f3 c4c5 b6c5 h2h3 f3h3 h1h3 "
                "d6e6 h3h7 e6d5 h7c7 d5c4 c7c5 c4c5").split()
FIFTY = ("e2e4 e7e5 d2d4 d7d5 b1c3 b8c6 g1f3 g8f6 e1e2 c8e6 c1h6 d8c8 f3d2 c8d8 c3a4 f6d7 "
         "h1g1 a8c8 h6f4 c6e7 a4b6 e7c6 d2c4 d8e7 c4a3 d7b8 f4e3 b8a6 b6d7 e7h4 d7b8 c6a5 "
         "a1c1 h4g5 d1e1 e6h3 e3d2 a5c4 a3b1 h3d7 d2a5 e8d8 e1b4 g5h6 c1e1 f8c5 b4b5 h6c6 "
         "a5d2 d7e6 d2c1 c5f8 b5a4 c4d2 e2d3 c6d6 b1a3 e6h3 a3b5 f8e7 e1e3 e7h4 f1e2 h4g3 "
         "a4a5 d2b1 c1d2 d6b4 a5a4 b4f8 e2f1 f8e8 a4a5 e8e6 a5b4 g3f4 e3f3 f4g5 b5a3 g5f4 "
         "g1h1 e6g4 f3e3 g4e6 a3c4 b1a3 b4a5 e6g4 d2e1 d8e7 a5b6 g4f3 c4d2 f4g5 b8d7 h3f5 "
         "b6h6 a3b1 h1g1 c8f8 d2b3 f8a8 b3d2 f5e6").split()
PROMO_SETUP = "e2e4 f7f5 e4f5 e8f7 f5f6 f7g6 f6e7 g6h6".split()  # white pawn on e7, e8 empty


# --- termination strings ----------------------------------------------------------

def test_termination_constants_match_arena_values():
    assert (G.CHECKMATE, G.STALEMATE, G.INSUFFICIENT_MATERIAL, G.THREEFOLD_REPETITION,
            G.FIFTY_MOVES, G.PLY_CAP, G.TIME_FORFEIT, G.ILLEGAL_MOVE, G.INVALID_OUTPUT,
            G.BAD_RETURN, G.EXCEPTION, G.CRASH, G.STARTUP_FAILURE, G.ABORTED) == (
        "checkmate", "stalemate", "insufficient_material", "threefold_repetition",
        "fifty_moves", "ply_cap", "time_forfeit", "illegal_move", "invalid_output",
        "bad_return", "exception", "crash", "startup_failure", "aborted")


# --- rule terminations ------------------------------------------------------------

def test_checkmate_by_white():
    out, w, b, _, _ = run(SCHOLAR_W, SCHOLAR_B)
    assert (out.result, out.termination) == ("1-0", "checkmate")
    assert out.moves == ["e2e4", "e7e5", "f1c4", "b8c6", "d1h5", "g8f6", "h5f7"]
    assert out.plies == 7


def test_checkmate_by_black():
    out, *_ = run(["f2f3", "g2g4"], ["e7e5", "d8h4"])
    assert (out.result, out.termination) == ("0-1", "checkmate")
    assert out.plies == 4


def test_stalemate():
    cfg = GameConfig(book=tuple(STALEMATE[:-1]))
    out, w, b, _, _ = run([STALEMATE[-1]], [], cfg)
    assert (out.result, out.termination) == ("1/2-1/2", "stalemate")
    assert out.plies == 19


def test_insufficient_material():
    cfg = GameConfig(book=tuple(INSUFFICIENT[:-1]))
    out, *_ = run([], [INSUFFICIENT[-1]], cfg)
    assert (out.result, out.termination) == ("1/2-1/2", "insufficient_material")


def test_threefold_detected_without_claim():
    w_moves = ["g1f3", "f3g1", "g1f3", "f3g1"]
    b_moves = ["g8f6", "f6g8", "g8f6", "f6g8"]
    out, w, b, _, _ = run(w_moves, b_moves)
    assert (out.result, out.termination) == ("1/2-1/2", "threefold_repetition")
    assert out.plies == 8


def test_threefold_not_ended_when_only_a_claim_is_possible():
    # After ply 7 Black *could* claim (f6g8 makes a third occurrence), but the position
    # itself has occurred only twice, so the game must go on and ask Black for a move.
    board = chess.Board()
    for u in ["g1f3", "g8f6", "f3g1", "f6g8", "g1f3", "g8f6", "f3g1"]:
        board.push_uci(u)
    assert board.can_claim_threefold_repetition() and not board.is_repetition(3)
    w_moves = ["g1f3", "f3g1", "g1f3", "f3g1", "b1c3"]
    b_moves = ["g8f6", "f6g8", "g8f6", "b8c6", "c6b8"]
    out, w, b, _, _ = run(w_moves, b_moves, GameConfig(ply_cap=10))
    assert len(b.gos()) == 5
    assert out.termination == "ply_cap"


def test_fifty_moves():
    cfg = GameConfig(book=tuple(FIFTY[:-1]), ply_cap=200)
    out, *_ = run([], [FIFTY[-1]], cfg)
    assert (out.result, out.termination) == ("1/2-1/2", "fifty_moves")
    assert out.plies == 104


def test_ply_cap_counts_book_plies():
    book = ("e2e4", "e7e5", "g1f3", "b8c6", "f1c4", "f8c5")
    out, w, b, _, _ = run(["a2a3"], ["a7a6"], GameConfig(book=book, ply_cap=8))
    assert (out.result, out.termination) == ("1/2-1/2", "ply_cap")
    assert out.plies == 8
    assert len(w.gos()) == 1 and len(b.gos()) == 1


def test_mate_on_the_cap_ply_wins():
    out, *_ = run(SCHOLAR_W, SCHOLAR_B, GameConfig(ply_cap=7))
    assert (out.result, out.termination) == ("1-0", "checkmate")


# --- time ---------------------------------------------------------------------------

def test_time_forfeit_by_deadline_kills_the_bot():
    out, w, b, _, _ = run([SILENT], [], GameConfig(white_base=30.0))
    assert (out.result, out.termination) == ("0-1", "time_forfeit")
    assert w.killed and not b.killed
    # deadline = time_left + allowance (median pong 5 ms + 0.5 ms wake); the fake clock did not move
    # between send and recv, so recv got the whole deadline.
    assert w.recv_timeouts[-1] == pytest.approx(30.0055)
    assert out.clocks["white"] == 0.0


def test_time_forfeit_by_charge():
    out, w, *_ = run([Mv("e2e4", dt=31.0, late=True)], [])
    assert (out.result, out.termination) == ("0-1", "time_forfeit")
    assert out.clocks["white"] == 0.0


def test_reply_just_inside_the_deadline_does_not_flag():
    # deadline = 30 + 0.0055; a reply 1 us before it is charged 29.999999 < 30 -> no flag.
    # (The exact charged == time_left boundary is covered in test_clock.py.)
    out, *_ = run([Mv("e2e4", dt=30.0055 - 1e-6), SILENT], ["e7e5"], GameConfig(white_base=30.0))
    assert out.termination == "time_forfeit"
    assert out.plies == 2  # the near-boundary move counted; White flagged on its second move
    assert out.records[0].time_left_after == pytest.approx(0.500001, abs=1e-7)


def test_increment_added_after_non_flagged_move():
    out, *_ = run(["e2e4", SILENT], [], GameConfig())
    rec = out.records[0]
    assert rec.charged == pytest.approx(0.0945)           # 0.100 - (0.005 + 0.0005) allowance
    assert rec.time_left_after == pytest.approx(30.4055)  # 30 - 0.0945 + 0.5


def test_allowance_capped_at_30ms():
    out, *_ = run(["e2e4", SILENT], [], white_kw={"pong_dts": [0.05] * 10},
                  black_kw={"pong_dts": [0.004] * 10})
    assert out.allowance["white"] == pytest.approx(0.030)
    assert out.allowance["black"] == pytest.approx(0.0045)   # 4 ms + 0.5 ms wake


def test_allowance_is_median_of_pings():
    cfg = GameConfig(ping_count=3)
    out, *_ = run([SILENT], [], cfg, white_kw={"pong_dts": [0.004, 0.020, 0.010]})
    assert out.allowance["white"] == pytest.approx(0.0105)   # median 10 ms + 0.5 ms wake


def test_wake_allowance_is_added_to_the_median_and_still_capped():
    cfg = GameConfig(ping_count=3, wake_allowance=0.002)
    out, *_ = run([SILENT], [], cfg, white_kw={"pong_dts": [0.004, 0.020, 0.010]},
                  black_kw={"pong_dts": [0.029] * 3})
    assert out.allowance["white"] == pytest.approx(0.012)
    assert out.allowance["black"] == pytest.approx(0.030)
    out, *_ = run([SILENT], [], GameConfig(ping_count=3, wake_allowance=0.0),
                  white_kw={"pong_dts": [0.010] * 3})
    assert out.allowance["white"] == pytest.approx(0.010)


def test_reply_stamped_before_go_was_sent_is_unsolicited():
    # A line the reader thread stamped before t_send can't be a reply to this go.
    out, *_ = run([Mv("e2e4", dt=-0.001)], [])
    assert (out.result, out.termination) == ("0-1", "invalid_output")


# --- pacing ---------------------------------------------------------------------------

def test_go_is_held_until_pace_after_previous_reply_and_hold_is_not_charged():
    out, w, b, _, clock = run([Mv("e2e4", dt=0.01), SILENT], [Mv("e7e5", dt=0.1)])
    w_go_t = w.gos()[0][0]
    w_reply_t = w_go_t + 0.01
    b_go_t = b.gos()[0][0]
    assert b_go_t - w_reply_t == pytest.approx(0.25)
    assert out.records[1].elapsed == pytest.approx(0.1)
    assert out.records[1].charged == pytest.approx(0.0945)   # 0.1 - 5.5 ms allowance


def test_hold_is_measured_from_the_reply_not_from_the_go():
    out, w, b, _, _ = run([Mv("e2e4", dt=1.0), SILENT], [Mv("e7e5", dt=0.1)])
    w_go_t = w.gos()[0][0]
    b_go_t = b.gos()[0][0]
    assert b_go_t - w_go_t == pytest.approx(1.25)


def test_first_go_held_pace_after_last_ping():
    out, w, b, _, _ = run([SILENT], [])
    last_pong_t = max(t + 0.005 for t, m in w.sent + b.sent if m["t"] == "ping")
    assert w.gos()[0][0] - last_pong_t >= 0.25 - 1e-9


def test_pings_are_interleaved_and_paced_per_side():
    out, w, b, _, _ = run([SILENT], [], GameConfig(ping_count=3))
    pings = [(name, t) for name, kind, t, _ in w.log if kind == "ping"]
    assert [n for n, _ in pings] == ["white", "black"] * 3
    for side in (w, b):
        times = [t for t, m in side.sent if m["t"] == "ping"]
        for prev, nxt in zip(times, times[1:]):
            assert nxt - (prev + 0.005) >= 0.25 - 1e-9


def test_ids_strictly_increase_and_go_carries_position_and_clock():
    book = ("e2e4", "e7e5")
    out, w, b, _, _ = run(["g1f3", SILENT], ["b8c6"], GameConfig(book=book))
    ids = [m["id"] for _, _, _, m in w.log if "id" in m]
    assert ids == sorted(ids) and len(set(ids)) == len(ids)
    go1 = w.gos()[0][1]
    assert go1["fen"] == START_FEN
    assert go1["moves"] == ["e2e4", "e7e5"]
    assert go1["time_left"] == 30.0 and go1["inc"] == 0.5
    go_b = b.gos()[0][1]
    assert go_b["moves"] == ["e2e4", "e7e5", "g1f3"]


# --- bad moves and bad output ---------------------------------------------------------

def test_illegal_move():
    out, *_ = run(["e2e5"], [])
    assert (out.result, out.termination) == ("0-1", "illegal_move")
    assert "e2e5" in out.detail and START_FEN in out.detail


def test_unparsable_uci_is_illegal_move():
    out, *_ = run(["zz"], [])
    assert out.termination == "illegal_move"


def test_null_move_is_illegal():
    out, *_ = run(["0000"], [])
    assert out.termination == "illegal_move"


def test_promotion_without_piece_is_illegal():
    cfg = GameConfig(book=tuple(PROMO_SETUP))
    out, *_ = run(["e7e8"], [], cfg)
    assert (out.result, out.termination) == ("0-1", "illegal_move")
    assert "e7e8" in out.detail


def test_promotion_with_piece_is_accepted():
    cfg = GameConfig(book=tuple(PROMO_SETUP), ply_cap=9)
    out, *_ = run(["e7e8q"], [], cfg)
    assert out.termination == "ply_cap"
    assert out.moves[-1] == "e7e8q"


def test_invalid_output_oversized():
    out, w, *_ = run([Err("oversized")], [])
    assert (out.result, out.termination) == ("0-1", "invalid_output")
    assert w.killed


def test_invalid_output_malformed():
    out, *_ = run(["e2e4"], [Err("malformed")])
    assert (out.result, out.termination) == ("1-0", "invalid_output")


def test_invalid_output_wrong_id():
    out, *_ = run([Raw(lambda i: {"t": "move", "id": i + 1, "uci": "e2e4"})], [])
    assert (out.result, out.termination) == ("0-1", "invalid_output")


def test_invalid_output_wrong_type():
    out, *_ = run([Raw(lambda i: {"t": "pong", "id": i})], [])
    assert out.termination == "invalid_output"


def test_invalid_output_unsolicited_extra_line():
    extra = Raw({"t": "move", "id": 999, "uci": "d2d4"}, dt=0.2)  # after the real move
    out, w, *_ = run([(Mv("e2e4"), extra), "d2d4"], ["e7e5"])
    assert (out.result, out.termination) == ("0-1", "invalid_output")
    assert len(w.gos()) == 1  # caught before White's second go was sent
    assert "unsolicited" in out.detail


def test_presend_reply_with_predicted_id_is_unsolicited():
    # White guesses its next go id (ids are sequential) and sends a move early.
    early = Raw(lambda i: {"t": "move", "id": i + 2, "uci": "d2d4"}, dt=0.15)
    out, w, *_ = run([(Mv("e2e4"), early), "d2d4"], ["e7e5"])
    assert out.termination == "invalid_output"
    assert len(w.gos()) == 1


def test_bad_return():
    out, *_ = run([err("bad_return", "get_move returned 'e2e4' (str)")], [])
    assert (out.result, out.termination) == ("0-1", "bad_return")
    assert "str" in out.detail


def test_exception():
    out, *_ = run(["e2e4"], [err("exception", "ZeroDivisionError: division by zero")])
    assert (out.result, out.termination) == ("1-0", "exception")
    assert "ZeroDivisionError" in out.detail


def test_crash_on_eof():
    out, w, *_ = run([Err("eof")], [])
    assert (out.result, out.termination) == ("0-1", "crash")


def test_crash_error_from_supervisor():
    out, *_ = run([err("crash", "bot process exited with code 3")], [])
    assert out.termination == "crash"


def test_supervisor_invalid_output_error_maps_to_invalid_output():
    out, *_ = run([err("crash", "invalid output: malformed")], [])
    assert out.termination == "invalid_output"


def test_startup_error_kind_mid_game_is_invalid_output():
    out, *_ = run([err("startup", "x")], [])
    assert out.termination == "invalid_output"


def test_error_detail_is_truncated():
    out, *_ = run([err("exception", "x" * 5000)], [])
    assert len(out.detail) <= 2100


# --- startup ------------------------------------------------------------------------

def test_startup_timeout():
    out, w, b, _, _ = run([], [], white_kw={"hello": SILENT})
    assert (out.result, out.termination) == ("0-1", "startup_failure")
    assert w.recv_timeouts[0] == pytest.approx(10.0)
    assert w.killed
    assert not w.gos() and not b.gos()


def test_startup_error_reply():
    hello = Raw({"t": "error", "id": None, "kind": "startup", "msg": "ImportError: no foo"})
    out, *_ = run([], [], black_kw={"hello": hello})
    assert (out.result, out.termination) == ("1-0", "startup_failure")
    assert "ImportError" in out.detail


def test_startup_eof_is_crash():
    out, *_ = run([], [], white_kw={"hello": Err("eof")})
    assert (out.result, out.termination) == ("0-1", "crash")


def test_startup_garbage_is_invalid_output():
    out, *_ = run([], [], white_kw={"hello": Err("malformed")})
    assert out.termination == "invalid_output"


def test_both_fail_startup_first_failure_decides():
    hello = Raw({"t": "error", "id": None, "kind": "startup", "msg": "black broke"})
    out, w, b, _, _ = run([], [], white_kw={"hello": SILENT}, black_kw={"hello": hello})
    assert (out.result, out.termination) == ("0-1", "startup_failure")
    assert "white" in out.detail and "black broke" in out.detail
    assert b.sent[0][1]["t"] == "hello"  # Black was still asked, to record its failure


def test_hello_order_white_then_black():
    out, w, b, _, _ = run([SILENT], [])
    hellos = [(n, t) for n, kind, t, _ in w.log if kind == "hello"]
    assert [n for n, _ in hellos] == ["white", "black"]
    assert hellos[1][1] >= hellos[0][1] + 0.2  # Black's hello after White's ready


def test_ping_timeout_is_startup_failure():
    out, *_ = run([], [], black_kw={"pong_dts": [SILENT] * 10})
    assert (out.result, out.termination) == ("1-0", "startup_failure")


def test_aborted_on_start_infra_error():
    clock = FakeClock()
    w = ScriptedTransport("white", clock, start_error=InfraError("docker down"))
    b = ScriptedTransport("black", clock)
    events = []
    out = play_game(w, b, GameConfig(), on_event=events.append, now=clock.now, sleep=clock.sleep)
    assert out.result is None and out.termination == "aborted"
    assert "docker down" in out.detail
    assert b.closed  # the side that did start is cleaned up
    assert events[-1]["type"] == "game_end" and events[-1]["termination"] == "aborted"


def test_aborted_on_infra_error_mid_game():
    out, w, b, _, _ = run(["e2e4"], ["e7e5"], black_kw={"send_error_on": "go"})
    assert out.result is None and out.termination == "aborted"
    assert w.closed and b.closed


def test_illegal_book_raises_before_starting():
    clock = FakeClock()
    w, b = ScriptedTransport("white", clock), ScriptedTransport("black", clock)
    with pytest.raises(ValueError):
        play_game(w, b, GameConfig(book=("e2e5",)), now=clock.now, sleep=clock.sleep)
    assert not w.started and not b.started


# --- end of game ------------------------------------------------------------------

def test_quit_sent_and_both_closed():
    out, w, b, _, _ = run(SCHOLAR_W, SCHOLAR_B)
    assert w.sent[-1][1] == {"t": "quit"} and b.sent[-1][1] == {"t": "quit"}
    assert w.closed and b.closed
    assert out.exit_info["white"].stderr_tail == "stderr of white"
    assert out.exit_info["black"].exit_code == 0


def test_move_records():
    out, *_ = run(SCHOLAR_W, SCHOLAR_B)
    r = out.records[0]
    assert (r.ply, r.color, r.uci, r.san) == (1, "white", "e2e4", "e4")
    assert r.elapsed == pytest.approx(0.1)
    assert r.raw_elapsed == pytest.approx(0.1)
    assert out.records[1].color == "black"
    assert out.records[-1].san == "Qxf7#"
    assert len(out.records) == 7


def test_book_plies_are_not_move_records():
    book = ("e2e4", "e7e5")
    out, *_ = run(["g1f3", SILENT], ["b8c6"], GameConfig(book=book))
    assert [r.ply for r in out.records] == [3, 4]
    assert out.moves[:3] == ["e2e4", "e7e5", "g1f3"]


# --- events -------------------------------------------------------------------------

def test_event_sequence_and_fields():
    out, _, _, events, _ = run(["e2e4", SILENT], ["e7e5"], GameConfig(white_base=20.0))
    assert [e["type"] for e in events] == ["turn", "move", "turn", "move", "turn", "game_end"]
    assert events[0] == {"type": "turn", "color": "white", "clocks": {"white": 20.0, "black": 30.0}}
    mv = events[1]
    assert set(mv) == {"type", "ply", "uci", "san", "fen", "clocks"}
    assert (mv["ply"], mv["uci"], mv["san"]) == (1, "e2e4", "e4")
    assert mv["fen"] == "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1"
    assert mv["clocks"]["white"] == pytest.approx(20.4055)
    assert mv["clocks"]["black"] == 30.0
    assert events[2]["color"] == "black"
    end = events[-1]
    assert end == {"type": "game_end", "result": "0-1", "termination": "time_forfeit",
                   "detail": out.detail}


# --- PGN ----------------------------------------------------------------------------

def test_pgn_headers_and_comments():
    book = ("e2e4", "e7e5")
    cfg = GameConfig(book=book, ply_cap=4,
                     headers={"Event": "Hackathon", "Round": "2", "White": "alpha", "Black": "beta"})
    out, *_ = run([Mv("g1f3", dt=0.35)], [Mv("b8c6", dt=1.25)], cfg)
    game = chess.pgn.read_game(io.StringIO(out.pgn))
    h = game.headers
    assert (h["Event"], h["Round"], h["White"], h["Black"]) == ("Hackathon", "2", "alpha", "beta")
    assert h["Result"] == "1/2-1/2"
    assert h["Termination"] == "ply_cap"
    assert h["TimeControl"] == "30+0.5"
    assert h["PlyCount"] == "4"
    nodes = list(game.mainline())
    assert [n.move.uci() for n in nodes] == ["e2e4", "e7e5", "g1f3", "b8c6"]
    assert nodes[0].comment == "book" and nodes[1].comment == "book"
    # 30 - (0.35 - 0.005) + 0.5 = 30.155 -> 30.2 ; 30 - (1.25 - 0.005) + 0.5 = 29.255 -> 29.3
    assert nodes[2].comment == "[%clk 0:00:30.2] [%emt 0.350]"
    assert nodes[3].comment == "[%clk 0:00:29.3] [%emt 1.250]"


def test_pgn_for_decisive_game_replays_legally():
    out, *_ = run(SCHOLAR_W, SCHOLAR_B)
    game = chess.pgn.read_game(io.StringIO(out.pgn))
    assert game.headers["Result"] == "1-0"
    assert game.headers["Termination"] == "checkmate"
    assert game.end().board().is_checkmate()


def test_pgn_aborted_result_star():
    clock = FakeClock()
    w = ScriptedTransport("white", clock, start_error=InfraError("x"))
    b = ScriptedTransport("black", clock)
    out = play_game(w, b, GameConfig(), now=clock.now, sleep=clock.sleep)
    assert chess.pgn.read_game(io.StringIO(out.pgn)).headers["Result"] == "*"


def test_pgn_time_control_uneven():
    cfg = GameConfig(white_base=30.0, white_inc=0.5, black_base=24.0, black_inc=0.0)
    out, *_ = run([SILENT], [], cfg)
    h = chess.pgn.read_game(io.StringIO(out.pgn)).headers
    assert h["WhiteTimeControl"] == "30+0.5" and h["BlackTimeControl"] == "24+0"


def test_clk_format_hours():
    assert G.format_clk(3725.25) == "1:02:05.2"
    assert G.format_clk(0.0) == "0:00:00.0"
    assert G.format_clk(59.96) == "0:01:00.0"


# --- fix round: termination order on the cap ply ----------------------------------------

def test_threefold_completed_on_the_cap_ply_is_threefold():
    w_moves = ["g1f3", "f3g1", "g1f3", "f3g1"]
    b_moves = ["g8f6", "f6g8", "g8f6", "f6g8"]
    out, *_ = run(w_moves, b_moves, GameConfig(ply_cap=8))
    assert (out.plies, out.termination) == (8, "threefold_repetition")


def test_fifty_moves_reached_on_the_cap_ply_is_fifty_moves():
    cfg = GameConfig(book=tuple(FIFTY[:-1]), ply_cap=104)
    out, *_ = run([], [FIFTY[-1]], cfg)
    assert (out.plies, out.termination) == (104, "fifty_moves")


# --- fix round: bot text in detail is sanitised -----------------------------------------

NASTY = "ValueError: \ud800 \x1b[2J\x00 pwned"


def test_bot_error_text_in_detail_is_sanitised():
    out, *_ = run([err("exception", NASTY)], [])
    assert out.termination == "exception"
    out.detail.encode("utf-8")                      # no lone surrogates left
    assert "\x1b" not in out.detail and "\x00" not in out.detail
    assert "pwned" in out.detail and r"\ud800" in out.detail


def test_startup_error_text_is_sanitised():
    hello = Raw({"t": "error", "id": None, "kind": "startup", "msg": NASTY})
    out, *_ = run([], [], white_kw={"hello": hello})
    out.detail.encode("utf-8")
    assert "\x1b" not in out.detail and "\x00" not in out.detail


def test_illegal_uci_in_detail_is_sanitised():
    out, *_ = run(["\x1b[2J\ud800"], [])
    assert out.termination == "illegal_move"
    out.detail.encode("utf-8")
    assert "\x1b" not in out.detail


def test_clean_bot_text_rules():
    c = G.clean_bot_text
    assert c("a\x1b[31mred\x1b[0m!") == "ared!"                  # ANSI CSI stripped
    assert c("x\x1b]0;title\x07y") == "xy"                        # OSC stripped
    assert c("tab\tnew\nline") == "tab\tnew\nline"                # \t and \n kept
    assert c("nul\x00bel\x07del\x7f") == r"nul\x00bel\x07del\x7f"
    assert c("bidi" + chr(0x202E) + "evil") == "bidi" + chr(92) + "u202eevil"  # format char
    assert c("\ud800") == r"\ud800"
    assert c("lone\x1b") == r"lone\x1b"
    long = c("x" * 5000 + "END", limit=100)
    assert len(long) <= 100 and long.endswith("END")


# --- fix round: PGN header escaping -----------------------------------------------------

def test_pgn_header_values_escape_backslash_then_quote():
    cfg = GameConfig(headers={"White": 'a"b\\c', "Black": 'x\ny"]'})
    out, *_ = run([SILENT], [], cfg)
    lines = out.pgn.splitlines()
    assert r'[White "a\"b\\c"]' in lines
    assert r'[Black "x y\"]"]' in lines
