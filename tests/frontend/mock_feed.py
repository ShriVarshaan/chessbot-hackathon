"""Stdlib-only mock of the arena display feed (PROTOCOL section 5).

    python tests/frontend/mock_feed.py --port 8765 --parallel 4 [--speed 1.0]
                                       [--script scenario.json] [--layout-change] [--seed N]

Serves arena/web/ statically, GET /api/state and GET /events (SSE).

Script file format (played once, starting when the first browser connects):
    {"parallel": 1, "events": [
        {"delay": 0.2, "event": "game_start", "data": {...PROTOCOL fields...}},
        {"delay": 0.5, "event": "move", "data": {"slot": 0, "game_id": "g", "uci": "e2e4"}}
    ]}
`delay` (seconds, scaled by --speed) is waited before the event. For `move` events the
fields ply, san, fen and clocks may be omitted; they are filled in with python-chess.
"""
import argparse
import json
import mimetypes
import queue
import random
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import chess

WEB = Path(__file__).resolve().parents[2] / "arena" / "web"

TEAMS = [
    ("t01", "Knights Who Say Ni"), ("t02", "<img src=x onerror=alert(1)>"), ("t03", "Pawn Stars"),
    ("t04", "Rook & Roll"), ("t05", "Bishop Bash"), ("t06", "Queen's Gambit Inc."),
    ("t07", "Zugzwang Zoo"), ("t08", "The Fianchettoes"), ("t09", "En Passant Sandwich"),
    ("t10", "Stockfish But Slower"),
    ("t11", "Discovered Check Mate"), ("t12", "Fork Lift"), ("t13", "Skewer Me Timbers"),
    ("t14", "Castle Crashers"), ("t15", "Tempo Tantrum"), ("t16", "Blunder Buss"),
]
NAMES = dict(TEAMS)
SCHOLAR = ["e2e4", "e7e5", "f1c4", "b8c6", "d1h5", "g8f6", "h5f7"]


class State:
    """Authoritative mock state; apply() both updates it and lets callers broadcast."""

    def __init__(self, parallel, title="Chess Bot Arena"):
        self.title = title
        self.lock = threading.RLock()
        self.parallel = parallel
        self.slots = [None] * parallel
        self.boards = [None] * parallel
        self.standings = []
        self.bracket = None
        self.status = {"phase": "idle", "round": 0, "paused": False, "message": "Waiting for the first game"}
        self.clients = []

    def snapshot(self):
        with self.lock:
            return {"title": self.title, "layout": {"parallel": self.parallel}, "slots": json.loads(json.dumps(self.slots)),
                    "standings": self.standings, "bracket": self.bracket, "status": self.status}

    def publish(self, event, data):
        with self.lock:
            if event == "layout":
                n = data["parallel"]
                self.parallel = n
                self.slots = (self.slots + [None] * n)[:n]
                self.boards = (self.boards + [None] * n)[:n]
            elif event == "game_start":
                i = data["slot"]
                if i >= self.parallel:
                    return
                b = chess.Board(data["fen"])
                for u in data.get("moves", []):
                    b.push_uci(u)
                self.boards[i] = b
                self.slots[i] = dict(data, moves=list(data.get("moves", [])), turn=None, result=None)
            elif event == "turn":
                s = self._slot(data)
                if s:
                    s["turn"] = data["color"]
                    s["clocks"] = data["clocks"]
            elif event == "move":
                s = self._slot(data)
                if s:
                    s["moves"].append(data["uci"])
                    s["clocks"] = data["clocks"]
                    s["turn"] = None
            elif event == "game_end":
                s = self._slot(data)
                if s:
                    s["result"] = data["result"]
                    s["termination"] = data["termination"]
                    s["detail"] = data.get("detail", "")
                    s["turn"] = None
            elif event == "standings":
                self.standings = data["rows"]
            elif event == "bracket":
                self.bracket = data
            elif event == "status":
                self.status = data
            payload = "event: %s\ndata: %s\n\n" % (event, json.dumps(data))
            for q in list(self.clients):
                try:
                    q.put_nowait(payload)
                except queue.Full:
                    self.clients.remove(q)

    def _slot(self, data):
        i = data["slot"]
        s = self.slots[i] if i < len(self.slots) else None
        return s if s and s["game_id"] == data["game_id"] else None

    def complete_move(self, data):
        """Fill ply/san/fen/clocks of a scripted move from the python-chess board."""
        with self.lock:
            i = data["slot"]
            b = self.boards[i]
            mv = chess.Move.from_uci(data["uci"])
            data.setdefault("san", b.san(mv))
            b.push(mv)
            data.setdefault("ply", len(b.move_stack))
            data.setdefault("fen", b.fen())
            data.setdefault("clocks", self.slots[i]["clocks"])
        return data


# ---------------------------------------------------------------- HTTP

def make_handler(state, hooks):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/events":
                return self.sse()
            if path == "/api/state":
                return self.send_bytes(json.dumps(state.snapshot()).encode(), "application/json")
            rel = "index.html" if path == "/" else path.lstrip("/")
            f = (WEB / rel).resolve()
            if WEB.resolve() not in f.parents or not f.is_file():
                return self.send_bytes(b"not found", "text/plain", 404)
            ctype = mimetypes.guess_type(str(f))[0] or "application/octet-stream"
            if f.suffix == ".svg":
                ctype = "image/svg+xml"
            self.send_bytes(f.read_bytes(), ctype)

        def send_bytes(self, body, ctype, code=200):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def sse(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            q = queue.Queue(maxsize=500)
            with state.lock:
                self.wfile.write(("event: snapshot\ndata: %s\n\n" % json.dumps(state.snapshot())).encode())
                self.wfile.flush()
                state.clients.append(q)
            hooks["on_client"]()
            try:
                while True:
                    try:
                        msg = q.get(timeout=10)
                    except queue.Empty:
                        msg = ": keepalive\n\n"
                    self.wfile.write(msg.encode())
                    self.wfile.flush()
            except (OSError, ValueError):
                pass
            finally:
                with state.lock:
                    if q in state.clients:
                        state.clients.remove(q)
    return H


# ---------------------------------------------------------------- scenarios

def clocks_dict(w, b):
    return {"white": round(w, 1), "black": round(b, 1)}


def win_of(m):
    """m = [stage, high, low, score]; a missing opponent is a bye."""
    if m[1] and m[2] is None:
        return m[1]
    if max(m[3]) >= 2:
        return m[1] if m[3][0] >= 2 else m[2]
    return None


class Default:
    def __init__(self, state, speed, rng, layout_change):
        self.s, self.speed, self.rng = state, speed, rng
        self.layout_change = layout_change
        self.game_no = 0
        self.scores = {t: [0.0, 0, 0.0] for t, _ in TEAMS}   # score, wins, buchholz stand-in
        self.workers = set()
        self.round = 1
        self.bracket_state = None
        self.busy = set()

    def sleep(self, secs):
        time.sleep(secs / self.speed)

    def start(self):
        self.s.publish("status", {"phase": "swiss", "round": 1, "paused": False, "message": "Round 1 under way"})
        self.spawn_workers()
        threading.Thread(target=self.meta_loop, daemon=True).start()
        if self.layout_change:
            threading.Thread(target=self.layout_loop, daemon=True).start()

    def spawn_workers(self):
        for i in range(self.s.parallel):
            if i not in self.workers:
                self.workers.add(i)
                threading.Thread(target=self.worker, args=(i,), daemon=True).start()

    def pick_pair(self):
        with self.s.lock:
            free = [t for t, _ in TEAMS if t not in self.busy]
            a, b = self.rng.sample(free, 2)
            self.busy.update((a, b))
        return a, b

    def worker(self, i):
        try:
            while i < self.s.parallel:
                self.sleep(self.rng.uniform(0.3, 1.5))
                if i >= self.s.parallel:
                    break
                self.play(i)
        finally:
            self.workers.discard(i)

    def play(self, i):
        self.game_no += 1
        gid = "g%04d" % self.game_no
        w, b = self.pick_pair()
        plan = self.rng.choice(["mate", "mate", "forfeit", "illegal", "draw", "random", "random"])
        board = chess.Board()
        book = []
        if plan != "mate":
            for _ in range(self.rng.choice([0, 0, 2, 4])):
                m = self.rng.choice(list(board.legal_moves))
                book.append(m.uci())
                board.push(m)
        start_fen = chess.Board().fen()
        low = self.rng.random() < 0.4
        clk = [self.rng.uniform(7, 14) if low else 60.0, self.rng.uniform(7, 14) if low else 60.0]
        stage = "swiss"
        self.s.publish("game_start", {
            "slot": i, "game_id": gid, "stage": stage, "round": self.round,
            "white": {"id": w, "name": NAMES[w]}, "black": {"id": b, "name": NAMES[b]},
            "fen": start_fen, "moves": book, "clocks": clocks_dict(*clk), "armageddon": plan == "random" and self.rng.random() < 0.15})
        target = self.rng.randint(24, 70)
        result = termination = detail = None
        ply = len(book)
        script = list(SCHOLAR) if plan == "mate" else None
        while i < self.s.parallel:
            if self.s.slots[i] is None or self.s.slots[i]["game_id"] != gid:
                self.busy.difference_update((w, b))
                return
            side = 0 if board.turn == chess.WHITE else 1
            color = "white" if side == 0 else "black"
            self.s.publish("turn", {"slot": i, "game_id": gid, "color": color, "clocks": clocks_dict(*clk)})
            self.sleep(0.3)
            if board.is_game_over(claim_draw=False):
                break
            if plan in ("forfeit", "illegal", "draw") and ply >= target:
                break
            if script is not None:
                uci = script.pop(0)
            else:
                uci = self.rng.choice(list(board.legal_moves)).uci()
            mv = chess.Move.from_uci(uci)
            san = board.san(mv)
            board.push(mv)
            ply += 1
            clk[side] = max(1.0, clk[side] - self.rng.uniform(0.2, 0.5))
            self.s.publish("move", {"slot": i, "game_id": gid, "ply": ply, "uci": uci, "san": san,
                                    "fen": board.fen(), "clocks": clocks_dict(*clk)})
            if script is not None and not script:
                break
            if plan == "random" and ply >= target and self.rng.random() < 0.5:
                break
        # decide result
        loser_side = 0 if board.turn == chess.WHITE else 1
        if board.is_checkmate():
            result = "0-1" if board.turn == chess.WHITE else "1-0"
            termination, detail = "checkmate", ""
        elif board.is_stalemate():
            result, termination, detail = "1/2-1/2", "stalemate", ""
        elif board.is_insufficient_material():
            result, termination, detail = "1/2-1/2", "insufficient_material", ""
        elif plan == "forfeit":
            clk[loser_side] = 3.0
            self.s.publish("turn", {"slot": i, "game_id": gid, "color": "white" if loser_side == 0 else "black",
                                    "clocks": clocks_dict(*clk)})
            self.sleep(3.2)
            result = "0-1" if loser_side == 0 else "1-0"
            termination, detail = "time_forfeit", "no move before the flag fell"
        elif plan == "illegal":
            self.s.publish("turn", {"slot": i, "game_id": gid, "color": "white" if loser_side == 0 else "black",
                                    "clocks": clocks_dict(*clk)})
            self.sleep(0.4)
            result = "0-1" if loser_side == 0 else "1-0"
            termination, detail = "illegal_move", "e2e5 is not legal here"
        else:
            result = "1/2-1/2"
            termination = self.rng.choice(["threefold_repetition", "fifty_moves", "ply_cap"])
            detail = ""
        if i < self.s.parallel and self.s.slots[i] and self.s.slots[i]["game_id"] == gid:
            self.s.publish("game_end", {"slot": i, "game_id": gid, "result": result,
                                        "termination": termination, "detail": detail})
            self.tally(w, b, result)
        self.busy.difference_update((w, b))
        self.sleep(5.0)

    def tally(self, w, b, result):
        with self.s.lock:
            if result == "1-0":
                self.scores[w][0] += 1; self.scores[w][1] += 1
            elif result == "0-1":
                self.scores[b][0] += 1; self.scores[b][1] += 1
            else:
                self.scores[w][0] += 0.5; self.scores[b][0] += 0.5
            order = sorted(self.scores, key=lambda t: (-self.scores[t][0], -self.scores[t][1], t))
            rows = []
            for r, t in enumerate(order, 1):
                sc, wins, _ = self.scores[t]
                rows.append({"rank": r, "team_id": t, "score": sc, "buchholz": round(sc * 1.5, 1),
                             "head_to_head": 0.5 if r % 3 == 0 else None,
                             "sonneborn_berger": round(sc * 0.75, 2), "wins": wins, "draw_order": r,
                             "name": NAMES[t]})
        self.s.publish("standings", {"rows": rows})

    def meta_loop(self):
        step = 0
        while True:
            self.sleep(8.0)
            step += 1
            self.advance_bracket(step)
            if step % 5 == 0:
                self.s.publish("status", {"phase": "swiss", "round": self.round, "paused": True,
                                          "message": "Paused: technical break"})
                self.sleep(3.0)
                self.round += 1
                self.s.publish("status", {"phase": "swiss", "round": self.round, "paused": False,
                                          "message": "Round %d under way" % self.round})

    def advance_bracket(self, step):
        ids = [t for t, _ in TEAMS][:7]
        if self.bracket_state is None:
            self.bracket_state = {
                "QF1": ["qf", ids[0], None, [0, 0]], "QF2": ["qf", ids[1], ids[6], [0, 0]],
                "QF3": ["qf", ids[2], ids[5], [0, 0]], "QF4": ["qf", ids[3], ids[4], [0, 0]],
                "SF1": ["sf", None, None, [0, 0]], "SF2": ["sf", None, None, [0, 0]],
                "F": ["final", None, None, [0, 0]],
            }
        bs = self.bracket_state
        for mid, m in bs.items():
            if m[1] and m[2] and max(m[3]) < 2 and self.rng.random() < 0.6:
                m[3][self.rng.randint(0, 1)] += 1
                break
        # byes and promotions
        for src, dst, slot in (("QF1", "SF1", 1), ("QF2", "SF1", 2), ("QF3", "SF2", 1), ("QF4", "SF2", 2),
                               ("SF1", "F", 1), ("SF2", "F", 2)):
            sm = bs[src]
            w = win_of(sm)
            if w:
                bs[dst][slot] = w
        matches = []
        for mid, m in bs.items():
            win = win_of(m)
            matches.append({"match_id": mid, "stage": m[0], "high_seed": m[1], "low_seed": m[2],
                            "high_name": NAMES.get(m[1]), "low_name": NAMES.get(m[2]),
                            "score": m[3], "winner": win})
        self.s.publish("bracket", {"matches": matches})

    def layout_loop(self):
        sizes = [1, 2, 4, 6, 8, 3]
        k = 0
        while True:
            self.sleep(20.0)
            k = (k + 1) % len(sizes)
            self.s.publish("layout", {"parallel": sizes[k]})
            self.spawn_workers()


class Scripted:
    def __init__(self, state, speed, script):
        self.s, self.speed, self.script = state, speed, script
        self.started = False

    def kick(self):
        if self.started:
            return
        self.started = True
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        for ev in self.script["events"]:
            time.sleep(ev.get("delay", 0) / self.speed)
            data = ev["data"]
            if ev["event"] == "move":
                data = self.s.complete_move(data)
            self.s.publish(ev["event"], data)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--parallel", type=int, default=4)
    ap.add_argument("--speed", type=float, default=1.0)
    ap.add_argument("--script")
    ap.add_argument("--layout-change", action="store_true")
    ap.add_argument("--seed", type=int, default=None)
    a = ap.parse_args(argv)

    script = json.loads(Path(a.script).read_text(encoding="utf-8")) if a.script else None
    state = State(script.get("parallel", a.parallel) if script else a.parallel,
                  script.get("title", "Chess Bot Arena") if script else "Chess Bot Arena (mock)")
    hooks = {"on_client": lambda: None}
    if script:
        sc = Scripted(state, a.speed, script)
        hooks["on_client"] = sc.kick
        for t, n in script.get("teams", []):
            NAMES[t] = n
    else:
        d = Default(state, a.speed, random.Random(a.seed), a.layout_change)
        started = []

        def on_client():
            if not started:
                started.append(1)
                d.start()
        hooks["on_client"] = on_client
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(state, hooks))
    srv.daemon_threads = True
    print("mock feed on http://127.0.0.1:%d/" % a.port, flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    sys.exit(main())
