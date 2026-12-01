"""Referee game loop (PROTOCOL §4). Plays one game between two Transports.

Used by play.py and the arena worker. Must not import `arena`; the termination strings below
are the values of `arena.models.Termination`.
"""
from __future__ import annotations

import re
import statistics
import unicodedata
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

import chess
import chess.pgn

from .clock import Clock
from .protocol import ProtocolError, validate_reply
from .transport import ExitInfo, InfraError, Transport

# Termination values (== arena.models.Termination values)
CHECKMATE = "checkmate"
STALEMATE = "stalemate"
INSUFFICIENT_MATERIAL = "insufficient_material"
THREEFOLD_REPETITION = "threefold_repetition"
FIFTY_MOVES = "fifty_moves"
PLY_CAP = "ply_cap"
TIME_FORFEIT = "time_forfeit"
ILLEGAL_MOVE = "illegal_move"
INVALID_OUTPUT = "invalid_output"
BAD_RETURN = "bad_return"
EXCEPTION = "exception"
CRASH = "crash"
STARTUP_FAILURE = "startup_failure"
ABORTED = "aborted"

WHITE, BLACK = "white", "black"
COLORS = (WHITE, BLACK)
DETAIL_MAX = 2000
INVALID_OUTPUT_PREFIX = "invalid output:"   # supervisor's error kind=crash for child garbage

_RULE_TERMINATIONS = {
    chess.Termination.CHECKMATE: CHECKMATE,
    chess.Termination.STALEMATE: STALEMATE,
    chess.Termination.INSUFFICIENT_MATERIAL: INSUFFICIENT_MATERIAL,
    chess.Termination.FIVEFOLD_REPETITION: THREEFOLD_REPETITION,
    chess.Termination.SEVENTYFIVE_MOVES: FIFTY_MOVES,
}
_ERROR_TERMINATIONS = {"exception": EXCEPTION, "bad_return": BAD_RETURN, "crash": CRASH}


@dataclass
class GameConfig:
    book: tuple[str, ...] = ()            # UCI plies played before bots move
    white_base: float = 30.0
    white_inc: float = 0.5
    black_base: float = 30.0
    black_inc: float = 0.5
    ply_cap: int = 150
    pace: float = 0.25
    startup_timeout: float = 10.0
    allowance_cap: float = 0.030
    # Fixed extra for waking the SIGSTOPped bot (SIGCONT) that a supervisor-answered ping
    # doesn't pay: T07a measured go-minus-ping at 0.46 ms (1 game) and 0.55 ms (4 games).
    wake_allowance: float = 0.0005
    ping_count: int = 10
    headers: dict = field(default_factory=dict)   # extra PGN headers (Event, Round, White, Black…)


@dataclass(frozen=True)
class MoveRecord:
    ply: int               # 1-based, counting book plies
    color: str
    uci: str
    san: str
    elapsed: float         # max(0, t_recv - t_send)
    charged: float
    time_left_after: float
    raw_elapsed: float     # t_recv - t_send, unclamped


@dataclass
class GameOutcome:
    result: str | None     # "1-0" | "0-1" | "1/2-1/2"; None when aborted
    termination: str
    detail: str
    moves: list[str]       # UCI, including book plies
    plies: int
    records: list[MoveRecord]
    allowance: dict[str, float]
    clocks: dict[str, float]
    exit_info: dict[str, ExitInfo | None]
    pgn: str
    ping_rtts: dict[str, list[float]] = field(default_factory=dict)


class _End(Exception):
    def __init__(self, result: str | None, termination: str, detail: str):
        super().__init__(termination)
        self.result, self.termination, self.detail = result, termination, detail


_ANSI_ESCAPE = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]"           # CSI ... final byte
    r"|\][^\x07\x1b]*(?:\x07|\x1b\\)?"      # OSC ... BEL or ST
    r"|[PX^_][^\x1b]*(?:\x1b\\)?"           # DCS / SOS / PM / APC ... ST
    r"|[@-Z\\-_])")                         # two-byte escapes


def clean_bot_text(text, limit: int = DETAIL_MAX) -> str:
    """Make bot-supplied text safe to store, log and display.

    Strips ANSI escape sequences, turns lone surrogates and every control or format character
    except newline and tab into a backslash escape, and keeps at most `limit` characters
    (the tail, which is where a traceback's message is).
    """
    text = _ANSI_ESCAPE.sub("", str(text))
    text = text.encode("utf-8", "backslashreplace").decode("utf-8")
    out = []
    for ch in text:
        if ch in "\n\t" or unicodedata.category(ch)[0] != "C":
            out.append(ch)
        elif ord(ch) <= 0xFF:
            out.append(f"\\x{ord(ch):02x}")
        else:
            out.append(f"\\u{ord(ch):04x}")
    text = "".join(out)
    if len(text) > limit:
        text = "..." + text[-(limit - 3):]
    return text


def _lose(color: str, termination: str, detail: str) -> _End:
    return _End("0-1" if color == WHITE else "1-0", termination,
                f"{color}: {clean_bot_text(detail)}")


def format_clk(seconds: float) -> str:
    """H:MM:SS.s for PGN [%clk], rounded to the nearest tenth."""
    tenths = int(round(max(0.0, seconds) * 10))
    hours, rem = divmod(tenths, 36000)
    minutes, rem = divmod(rem, 600)
    return f"{hours}:{minutes:02d}:{rem // 10:02d}.{rem % 10}"


def _clean_header(value) -> str:
    """PGN tag value: printable only, then escape backslash and quote (PGN spec 8.1.1).

    python-chess writes header values verbatim, so this is the only escaping that happens.
    """
    text = "".join(ch if ch.isprintable() else " " for ch in str(value))
    return text.replace("\\", "\\\\").replace('"', '\\"')


def play_game(white: Transport, black: Transport, cfg: GameConfig,
              on_event: Callable[[dict], None] | None = None,
              now: Callable[[], float] = time.perf_counter,
              sleep: Callable[[float], None] = time.sleep) -> GameOutcome:
    board = chess.Board()
    for uci in cfg.book:
        board.push_uci(uci)  # ValueError on a bad book, before anything is started
    return _Game(white, black, cfg, board, on_event, now, sleep).run()


class _Game:
    def __init__(self, white, black, cfg, board, on_event, now, sleep):
        self.tr = {WHITE: white, BLACK: black}
        self.cfg = cfg
        self.board = board
        self.book_len = len(board.move_stack)
        self.emit = on_event or (lambda event: None)
        self.now = now
        self.sleep = sleep
        self.clocks = {WHITE: Clock(cfg.white_base, cfg.white_inc),
                       BLACK: Clock(cfg.black_base, cfg.black_inc)}
        self.allowance = {WHITE: 0.0, BLACK: 0.0}
        self.ping_rtts: dict[str, list[float]] = {WHITE: [], BLACK: []}
        self.records: list[MoveRecord] = []
        self.started: set[str] = set()
        self.last_reply: dict[str, float | None] = {WHITE: None, BLACK: None}
        self.last_any: float | None = None
        self._next_id = 0

    # -- driver ------------------------------------------------------------------------
    def run(self) -> GameOutcome:
        try:
            result, termination, detail = self._play()
        except BaseException:
            self._shutdown(hard=True)
            raise
        exit_info = self._shutdown(hard=False)
        outcome = GameOutcome(
            result=result, termination=termination, detail=detail,
            moves=[m.uci() for m in self.board.move_stack], plies=len(self.board.move_stack),
            records=list(self.records), allowance=dict(self.allowance),
            clocks={c: self.clocks[c].time_left for c in COLORS}, exit_info=exit_info,
            pgn=self._pgn(result, termination), ping_rtts=self.ping_rtts)
        self.emit({"type": "game_end", "result": result, "termination": termination,
                   "detail": detail})
        return outcome

    def _play(self):
        try:
            self._start_both()
            self._handshake()
            self._calibrate()
            self._check_board()
            while True:
                self._turn()
        except _End as end:
            return end.result, end.termination, end.detail
        except InfraError as exc:
            return None, ABORTED, f"infrastructure error: {exc}"[:DETAIL_MAX]

    def _shutdown(self, hard: bool) -> dict[str, ExitInfo | None]:
        for color in COLORS:
            if color not in self.started:
                continue
            try:
                if hard:
                    self.tr[color].kill()
                else:
                    self.tr[color].send({"t": "quit"})
            except (InfraError, OSError):
                pass
        info: dict[str, ExitInfo | None] = {}
        for color in COLORS:
            try:
                info[color] = self.tr[color].close()
            except (InfraError, OSError):
                info[color] = None
        return info

    # -- phases ------------------------------------------------------------------------
    def _start_both(self) -> None:
        errors: dict[str, BaseException] = {}

        def start(color: str) -> None:
            try:
                self.tr[color].start()
                self.started.add(color)
            except BaseException as exc:  # re-raised on the main thread below
                errors[color] = exc

        helper = threading.Thread(target=start, args=(BLACK,), daemon=True)
        helper.start()
        start(WHITE)
        helper.join()
        for exc in errors.values():
            if not isinstance(exc, InfraError):
                raise exc
        if errors:
            raise InfraError("; ".join(f"{c}: {errors[c]}" for c in COLORS if c in errors))

    def _handshake(self) -> None:
        failures = []
        for color in COLORS:
            failure = self._hello(color)
            if failure:
                failures.append((color, *failure))
        if failures:
            color, termination, _ = failures[0]
            detail = "; ".join(f"{c}: {t}: {d}" for c, t, d in failures)
            end = _lose(color, termination, "")
            raise _End(end.result, termination, clean_bot_text(detail, 2 * DETAIL_MAX))

    def _hello(self, color: str):
        tr = self.tr[color]
        t_send = tr.send({"t": "hello", "v": 1})
        r = tr.recv(self.cfg.startup_timeout - (self.now() - t_send))
        if r.error == "timeout":
            tr.kill()
            return STARTUP_FAILURE, f"no ready within {self.cfg.startup_timeout:g} s"
        if r.error == "eof":
            return CRASH, "process exited before ready"
        if r.error:
            tr.kill()
            return INVALID_OUTPUT, f"{r.error} output during startup"
        try:
            validate_reply(r.msg, {"ready", "error"}, None)
        except ProtocolError as exc:
            tr.kill()
            return INVALID_OUTPUT, f"invalid startup reply ({exc.detail})"
        if r.msg["t"] == "error":
            return self._error_termination(r.msg, startup=True)
        self.last_reply[color] = r.t_recv
        return None

    def _calibrate(self) -> None:
        for _ in range(self.cfg.ping_count):
            for color in COLORS:
                self._ping(color)
        for color in COLORS:
            rtts = self.ping_rtts[color]
            med = statistics.median(rtts) if rtts else 0.0
            self.allowance[color] = min(self.cfg.allowance_cap,
                                        max(0.0, med) + max(0.0, self.cfg.wake_allowance))

    def _ping(self, color: str) -> None:
        tr = self.tr[color]
        self._hold(self.last_reply[color])
        pid = self._new_id()
        t_send = tr.send({"t": "ping", "id": pid})
        r = tr.recv(self.cfg.startup_timeout - (self.now() - t_send))
        if r.error == "timeout":
            tr.kill()
            raise _lose(color, STARTUP_FAILURE, "no pong to calibration ping")
        if r.error == "eof":
            raise _lose(color, CRASH, "process exited during calibration")
        if r.error:
            tr.kill()
            raise _lose(color, INVALID_OUTPUT, f"{r.error} output during calibration")
        try:
            validate_reply(r.msg, {"pong"}, pid)
        except ProtocolError as exc:
            tr.kill()
            raise _lose(color, INVALID_OUTPUT, f"invalid pong ({exc.detail})") from None
        if r.t_recv < t_send:
            tr.kill()
            raise _lose(color, INVALID_OUTPUT, "unsolicited pong (received before ping)")
        self.ping_rtts[color].append(r.t_recv - t_send)
        self.last_reply[color] = r.t_recv
        self.last_any = r.t_recv

    def _turn(self) -> None:
        board = self.board
        color = WHITE if board.turn == chess.WHITE else BLACK
        tr, clock, allowance = self.tr[color], self.clocks[color], self.allowance[color]

        self._hold(self.last_any)
        early = tr.recv(0)
        if early.error == "eof":
            raise _lose(color, CRASH, "process exited between turns")
        if early.error != "timeout":
            tr.kill()
            raise _lose(color, INVALID_OUTPUT, "unsolicited output before go")

        self.emit({"type": "turn", "color": color, "clocks": self._clock_view()})
        gid = self._new_id()
        go = {"t": "go", "id": gid, "fen": chess.STARTING_FEN,
              "moves": [m.uci() for m in board.move_stack],
              "time_left": clock.time_left, "inc": clock.inc}
        deadline = clock.time_left + allowance
        t_send = tr.send(go)
        r = tr.recv(deadline - (self.now() - t_send))

        if r.error == "timeout":
            tr.kill()
            clock.time_left = 0.0
            raise _lose(color, TIME_FORFEIT, f"no reply within {deadline:.3f} s")
        if r.error == "eof":
            raise _lose(color, CRASH, "process exited during its turn")
        if r.error:
            tr.kill()
            raise _lose(color, INVALID_OUTPUT, f"{r.error} output")
        if r.t_recv < t_send:
            tr.kill()
            raise _lose(color, INVALID_OUTPUT, "unsolicited reply (received before go was sent)")
        try:
            validate_reply(r.msg, {"move", "error"}, gid)
        except ProtocolError as exc:
            tr.kill()
            raise _lose(color, INVALID_OUTPUT, f"invalid reply ({exc.detail})") from None
        if r.msg["t"] == "error":
            termination, text = self._error_termination(r.msg, startup=False)
            raise _lose(color, termination, text)

        uci = r.msg["uci"]
        try:
            move = chess.Move.from_uci(uci)
        except ValueError:
            move = None
        if move is None or not board.is_legal(move):
            raise _lose(color, ILLEGAL_MOVE, f"illegal move {uci[:16]!r} in {board.fen()}")

        raw = r.t_recv - t_send
        before = clock.time_left
        charge = clock.charge(raw, allowance)
        if charge.flagged:
            raise _lose(color, TIME_FORFEIT,
                        f"used {charge.charged:.3f} s with {before:.3f} s left")

        san = board.san(move)
        board.push(move)
        ply = len(board.move_stack)
        uci_played = board.move_stack[-1].uci()
        self.records.append(MoveRecord(ply, color, uci_played, san, max(0.0, raw),
                                       charge.charged, charge.time_left_after, raw))
        self.last_any = r.t_recv
        self.emit({"type": "move", "ply": ply, "uci": uci_played, "san": san,
                   "fen": board.fen(), "clocks": self._clock_view()})
        self._check_board()

    def _check_board(self) -> None:
        board = self.board
        outcome = board.outcome()  # no claims: mate, stalemate, insufficient, 5-fold, 75-move
        if outcome is not None:
            termination = _RULE_TERMINATIONS[outcome.termination]
            if termination == CHECKMATE:
                winner = WHITE if outcome.winner == chess.WHITE else BLACK
                detail = f"{winner} checkmates"
            else:
                detail = termination.replace("_", " ")
            raise _End(outcome.result(), termination, detail)
        if board.is_repetition(3):
            raise _End("1/2-1/2", THREEFOLD_REPETITION, "position occurred three times")
        if board.is_fifty_moves():
            raise _End("1/2-1/2", FIFTY_MOVES, "fifty moves without capture or pawn move")
        if len(board.move_stack) >= self.cfg.ply_cap:
            raise _End("1/2-1/2", PLY_CAP, f"ply cap {self.cfg.ply_cap} reached")

    # -- helpers ---------------------------------------------------------------------
    def _error_termination(self, msg: dict, startup: bool) -> tuple[str, str]:
        kind = msg["kind"]
        text = clean_bot_text(msg["msg"])
        if kind == "crash" and text.startswith(INVALID_OUTPUT_PREFIX):
            return INVALID_OUTPUT, text
        if startup:
            return STARTUP_FAILURE, f"{kind}: {text}"
        if kind in _ERROR_TERMINATIONS:
            return _ERROR_TERMINATIONS[kind], f"{kind}: {text}"
        return INVALID_OUTPUT, f"unexpected error kind {kind!r} during a turn: {text}"

    def _hold(self, since: float | None) -> None:
        if since is None:
            return
        remaining = self.cfg.pace - (self.now() - since)
        if remaining > 0:
            self.sleep(remaining)

    def _new_id(self) -> int:
        self._next_id += 1
        return self._next_id

    def _clock_view(self) -> dict[str, float]:
        return {c: self.clocks[c].time_left for c in COLORS}

    def _pgn(self, result: str | None, termination: str) -> str:
        cfg = self.cfg
        game = chess.pgn.Game()
        for key, value in cfg.headers.items():
            game.headers[str(key)] = _clean_header(value)
        game.headers["Result"] = result or "*"
        game.headers["Termination"] = termination
        tc_white = f"{cfg.white_base:g}+{cfg.white_inc:g}"
        tc_black = f"{cfg.black_base:g}+{cfg.black_inc:g}"
        if tc_white == tc_black:
            game.headers["TimeControl"] = tc_white
        else:
            game.headers["TimeControl"] = "?"
            game.headers["WhiteTimeControl"] = tc_white
            game.headers["BlackTimeControl"] = tc_black
        game.headers["PlyCount"] = str(len(self.board.move_stack))
        by_ply = {rec.ply: rec for rec in self.records}
        node = game
        for ply, move in enumerate(self.board.move_stack, start=1):
            node = node.add_variation(move)
            if ply <= self.book_len:
                node.comment = "book"
            elif ply in by_ply:
                rec = by_ply[ply]
                node.comment = f"[%clk {format_clk(rec.time_left_after)}] [%emt {rec.elapsed:.3f}]"
        exporter = chess.pgn.StringExporter(headers=True, variations=False, comments=True)
        return game.accept(exporter)
