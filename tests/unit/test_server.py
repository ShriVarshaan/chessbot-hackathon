"""Display server (T12): static files, /api/state, SSE fan-out, hardening."""
from __future__ import annotations

import http.client
import json
import socket
import threading
import time

import pytest

from arena.server import DisplayServer

SNAP = {"title": "Test Cup", "layout": {"parallel": 2}, "slots": [None, None],
        "standings": [], "bracket": None,
        "status": {"phase": "swiss", "round": 1, "paused": False, "message": ""}}
START = {"slot": 0, "game_id": "S1-P1-G1", "stage": "swiss", "round": 1,
         "white": {"id": "a", "name": "A"}, "black": {"id": "b", "name": "B"},
         "fen": "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
         "moves": ["e2e4"], "clocks": {"white": 30.0, "black": 30.0}, "armageddon": False}


@pytest.fixture
def srv():
    s = DisplayServer(lambda: SNAP, host="127.0.0.1", port=0, max_queue=50)
    s.start()
    yield s
    s.stop()


def get(srv, path, method="GET"):
    c = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5)
    c.request(method, path)
    r = c.getresponse()
    body = r.read()
    c.close()
    return r, body


class SSE:
    """Minimal SSE reader over a raw socket."""

    def __init__(self, port):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=5)
        self.sock.sendall(b"GET /events HTTP/1.1\r\nHost: x\r\n\r\n")
        self.buf = b""
        head = self._until(b"\r\n\r\n")
        assert b"200" in head.split(b"\r\n")[0]
        self.headers = head.decode()

    def _until(self, sep):
        while sep not in self.buf:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise EOFError
            self.buf += chunk
        part, self.buf = self.buf.split(sep, 1)
        return part

    def event(self):
        while True:
            block = self._until(b"\n\n").decode()
            lines = block.split("\n")
            ev = [ln[7:] for ln in lines if ln.startswith("event: ")]
            data = [ln[6:] for ln in lines if ln.startswith("data: ")]
            if ev:
                return ev[0], json.loads(data[0])

    def close(self):
        self.sock.close()


def wait_clients(srv, n, timeout=5):
    end = time.monotonic() + timeout
    while srv.client_count != n and time.monotonic() < end:
        time.sleep(0.01)
    assert srv.client_count == n


def test_static_files_and_types(srv):
    r, body = get(srv, "/")
    assert r.status == 200 and b"<html" in body.lower()
    assert r.getheader("Content-Security-Policy").startswith("default-src 'self'")
    assert r.getheader("Cache-Control") == "no-cache"
    r, _ = get(srv, "/app.js")
    assert r.status == 200 and "javascript" in r.getheader("Content-Type")
    r, _ = get(srv, "/style.css")
    assert "text/css" in r.getheader("Content-Type")


@pytest.mark.parametrize("path", ["/../arena/store.py", "/%2e%2e/store.py", "/%2e%2e%2fstore.py",
                                  "/..%5cstore.py", "/pieces/../../server.py", "/pieces/",
                                  "/nope.js", "/.hidden"])
def test_traversal_and_missing_rejected(srv, path):
    r, body = get(srv, path)
    assert r.status == 404


def test_api_state(srv):
    r, body = get(srv, "/api/state")
    assert r.status == 200 and json.loads(body) == SNAP


def test_post_is_405(srv):
    r, _ = get(srv, "/api/state", method="POST")
    assert r.status == 405


def test_long_request_line_refused(srv):
    s = socket.create_connection(("127.0.0.1", srv.port), timeout=5)
    s.sendall(b"GET /" + b"a" * 9000 + b" HTTP/1.1\r\nHost: x\r\n\r\n")
    assert b"414" in s.recv(1024).split(b"\r\n")[0]
    s.close()


def test_sse_snapshot_then_events_in_order(srv):
    c = SSE(srv.port)
    assert "text/event-stream" in c.headers and "X-Accel-Buffering: no" in c.headers
    assert c.event() == ("snapshot", SNAP)
    wait_clients(srv, 1)
    srv.sink("game_start", START)
    for i, uci in enumerate(["e7e5", "g1f3", "b8c6"]):
        srv.sink("move", {"slot": 0, "game_id": "S1-P1-G1", "ply": i + 2, "uci": uci,
                          "san": "x", "fen": "f", "clocks": {"white": 29.0, "black": 29.0}})
    assert c.event()[0] == "game_start"
    assert [c.event()[1]["uci"] for _ in range(3)] == ["e7e5", "g1f3", "b8c6"]
    c.close()
    # the mirror has the moves for a reconnecting browser
    slot = srv.state()["slots"][0]
    assert slot["moves"] == ["e2e4", "e7e5", "g1f3", "b8c6"] and slot["fen"] == START["fen"]
    c2 = SSE(srv.port)
    ev, snap = c2.event()
    assert ev == "snapshot" and snap["slots"][0]["moves"][-1] == "b8c6"
    c2.close()


def test_hostile_text_is_ascii_json(srv):
    c = SSE(srv.port)
    c.event()
    wait_clients(srv, 1)
    srv.sink("status", {"phase": "swiss", "round": 1, "paused": False,
                        "message": "evil \n\x1b[31m<script>"})
    raw = c._until(b"\n\n")
    assert b"\x1b" not in raw and raw.count(b"\n") == 1
    c.close()


def test_slow_client_dropped_without_blocking(srv):
    c = SSE(srv.port)          # never reads after the headers
    wait_clients(srv, 1)
    big = {"phase": "swiss", "round": 1, "paused": False, "message": "x" * 4000}
    worst = 0.0
    for _ in range(2000):
        t = time.perf_counter()
        srv.sink("status", big)
        worst = max(worst, time.perf_counter() - t)
    assert srv.dropped >= 1 and srv.client_count == 0
    assert worst < 0.05      # generous for a loaded CI machine; typical is ~20 us
    c.close()


def test_sink_timing_with_a_stalled_client(srv):
    c = SSE(srv.port)
    wait_clients(srv, 1)
    times = []
    for _ in range(40):
        t = time.perf_counter()
        srv.sink("turn", {"slot": 0, "game_id": "x", "color": "white", "clocks": {}})
        times.append(time.perf_counter() - t)
    times.sort()
    assert times[len(times) // 2] < 0.001
    c.close()


def test_twenty_clients_all_receive(srv):
    clients = [SSE(srv.port) for _ in range(20)]
    for c in clients:
        assert c.event()[0] == "snapshot"
    wait_clients(srv, 20)
    srv.sink("standings", {"rows": [{"team_id": "a", "name": "A"}]})
    for c in clients:
        assert c.event() == ("standings", {"rows": [{"team_id": "a", "name": "A"}]})
        c.close()


def test_resume_and_layout_push_a_snapshot(srv):
    c = SSE(srv.port)
    c.event()
    wait_clients(srv, 1)
    srv.sink("status", {"phase": "swiss", "round": 1, "paused": True, "message": ""})
    srv.sink("status", {"phase": "swiss", "round": 1, "paused": False, "message": ""})
    assert [c.event()[0] for _ in range(3)] == ["status", "status", "snapshot"]
    srv.sink("game_start", START)
    srv.sink("layout", {"parallel": 1})
    assert c.event()[0] == "game_start"
    ev, d = c.event()
    assert (ev, d) == ("layout", {"parallel": 1})
    ev, snap = c.event()
    assert ev == "snapshot" and snap["layout"] == {"parallel": 1} and len(snap["slots"]) == 1
    srv.sink("layout", {"parallel": 3})
    c.event()
    ev, snap = c.event()
    assert ev == "snapshot" and len(snap["slots"]) == 3 and snap["slots"][0]["game_id"]
    c.close()


def test_layout_shrink_keeps_a_draining_slot():
    s = DisplayServer(None, port=0)
    s.sink("layout", {"parallel": 4})
    s.sink("game_start", dict(START, slot=3))
    s.sink("layout", {"parallel": 2})
    assert len(s.state()["slots"]) == 4            # slot 3 still playing
    s.sink("game_end", {"slot": 3, "game_id": START["game_id"], "result": "1-0",
                        "termination": "checkmate", "detail": ""})
    s.sink("layout", {"parallel": 2})
    assert len(s.state()["slots"]) == 2


def test_sink_never_raises():
    s = DisplayServer(None, port=0)
    s.sink("layout", {"no": "parallel"})
    s.sink("move", {"slot": "x"})
    s.sink("game_start", {})


def test_connection_cap_and_idle_timeout():
    srv = DisplayServer(lambda: SNAP, port=0, max_connections=3)
    srv.start()
    try:
        idle = [socket.create_connection(("127.0.0.1", srv.port), timeout=5) for _ in range(3)]
        time.sleep(0.3)
        extra = socket.create_connection(("127.0.0.1", srv.port), timeout=5)
        extra.sendall(b"GET /api/state HTTP/1.1\r\nHost: x\r\n\r\n")
        assert extra.recv(100) == b""             # closed at once: over the cap
        extra.close()
        for s in idle:
            s.close()
        time.sleep(0.3)
        r, _ = get(srv, "/api/state")            # slots freed again
        assert r.status == 200
    finally:
        srv.stop()
