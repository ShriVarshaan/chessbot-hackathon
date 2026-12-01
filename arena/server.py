"""Live display server (PLAN 2.9, PROTOCOL 5, brief T12): static files, /api/state, /events (SSE).

stdlib only. The scheduler calls `sink(event, data)` from its main loop; the server keeps a
mirror of the display state built from those events (seeded once from `snapshot_fn()`), so
HTTP threads never touch scheduler or store objects. Each browser gets a bounded queue; a
client whose queue fills is disconnected (it reconnects and gets a fresh snapshot), so a
stalled browser can never block the tournament.

Ordering: `sink` applies an event to the mirror and fans it out under one lock, and a new
client receives its snapshot and registers its queue under the same lock, so every client sees
snapshot + exactly the events after it, in order.
"""
from __future__ import annotations

import copy
import json
import mimetypes
import queue
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable
from urllib.parse import unquote, urlsplit

WEB_ROOT = Path(__file__).resolve().parent / "web"
PING_EVERY = 15.0
MAX_REQUEST_LINE = 8192
MAX_CONNECTIONS = 64      # browsers on the LAN; anything beyond is closed at once
SOCKET_TIMEOUT = 10.0     # idle/stalled sockets (request read, SSE write) are dropped
CSP = "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
_MIME = {".svg": "image/svg+xml", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".html": "text/html; charset=utf-8",
         ".json": "application/json", ".png": "image/png", ".ico": "image/x-icon",
         ".woff2": "font/woff2"}


def _encode(event: str, data) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=True)}\n\n".encode("ascii")


def empty_state(title: str = "Chess Bot Arena") -> dict:
    return {"title": title, "layout": {"parallel": 0}, "slots": [], "standings": [],
            "bracket": None, "status": {"phase": "idle", "round": 0, "paused": False,
                                        "message": ""}}


class _Client:
    __slots__ = ("q", "conn", "dead")

    def __init__(self, q: queue.Queue, conn):
        self.q = q
        self.conn = conn
        self.dead = threading.Event()

    def drop(self) -> None:
        self.dead.set()
        try:
            self.conn.shutdown(socket.SHUT_RDWR)     # unblocks a writer stuck on a full socket
        except OSError:
            pass


class _CappedServer(ThreadingHTTPServer):
    """At most MAX_CONNECTIONS handler threads: idle sockets can't exhaust the referee
    process's threads or file descriptors (it shares them with the tournament)."""
    daemon_threads = True

    def __init__(self, *a, max_connections: int = MAX_CONNECTIONS, **kw):
        self._slots = threading.BoundedSemaphore(max_connections)
        super().__init__(*a, **kw)

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


class DisplayServer:
    def __init__(self, snapshot_fn: Callable[[], dict] | None = None, host: str = "127.0.0.1",
                 port: int = 8000, web_root: str | Path = WEB_ROOT, max_queue: int = 1000,
                 max_connections: int = MAX_CONNECTIONS):
        self.snapshot_fn = snapshot_fn
        self.host = host
        self.port = port
        self.web_root = Path(web_root).resolve()
        self.max_queue = max_queue
        self.max_connections = max_connections
        self._lock = threading.Lock()
        self._clients: list[_Client] = []
        self._state = empty_state()
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.dropped = 0

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        self.refresh()
        self._httpd = _CappedServer((self.host, self.port), _make_handler(self),
                                    max_connections=self.max_connections)
        self.port = self._httpd.server_address[1]
        self._thread = threading.Thread(target=self._httpd.serve_forever,
                                        kwargs={"poll_interval": 0.2}, daemon=True,
                                        name="display-server")
        self._thread.start()

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        with self._lock:
            for c in self._clients:
                c.drop()
            self._clients.clear()

    @property
    def url(self) -> str:
        host = "localhost" if self.host in ("127.0.0.1", "0.0.0.0", "") else self.host
        return f"http://{host}:{self.port}/"

    def refresh(self) -> None:
        """Re-seed the mirror from snapshot_fn() (call from the thread that owns the state)."""
        if self.snapshot_fn is None:
            return
        try:
            snap = self.snapshot_fn()
        except Exception:
            return
        with self._lock:
            self._state = copy.deepcopy(snap)
            self._broadcast(_encode("snapshot", self._state))

    # ------------------------------------------------------------------ events
    def sink(self, event: str, data: dict) -> None:
        """Apply and fan out one event. Never blocks on a client and never raises."""
        try:
            with self._lock:
                resync = self._apply(event, data)
                self._broadcast(_encode(event, data))
                if resync:
                    self._broadcast(_encode("snapshot", self._state))
        except Exception:
            pass

    def state(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._state)

    def _broadcast(self, payload: bytes) -> None:
        for c in list(self._clients):
            try:
                c.q.put_nowait(payload)
            except queue.Full:
                self._clients.remove(c)
                self.dropped += 1
                c.drop()

    def _slot(self, data: dict) -> dict | None:
        i = data.get("slot")
        slots = self._state["slots"]
        if not isinstance(i, int) or not 0 <= i < len(slots):
            return None
        s = slots[i]
        return s if s and s.get("game_id") == data.get("game_id") else None

    def _apply(self, event: str, data: dict) -> bool:
        """Update the mirror; True when clients should also get a fresh snapshot."""
        st = self._state
        if event == "layout":
            n = int(data["parallel"])
            st["layout"] = {"parallel": n}
            slots = st["slots"]
            live = [i for i, s in enumerate(slots) if s and not s.get("result")]
            width = max([n] + [i + 1 for i in live])
            st["slots"] = [s if i < n or i in live else None
                           for i, s in enumerate((slots + [None] * width)[:width])]
            return True                       # covers shrink-then-grow (T06 constraint)
        if event == "game_start":
            i = int(data["slot"])
            slots = st["slots"]
            if i >= len(slots):
                slots.extend([None] * (i + 1 - len(slots)))
            slots[i] = dict(copy.deepcopy(data), moves=list(data.get("moves", [])),
                            turn=None, result=None)
        elif event == "turn":
            s = self._slot(data)
            if s:
                s["turn"] = data.get("color")
                s["clocks"] = data.get("clocks", s.get("clocks"))
        elif event == "move":
            s = self._slot(data)
            if s:
                s["moves"].append(data.get("uci"))
                s["clocks"] = data.get("clocks", s.get("clocks"))
                s["turn"] = None
        elif event == "game_end":
            s = self._slot(data)
            if s:
                s.update(result=data.get("result"), termination=data.get("termination"),
                         detail=data.get("detail", ""), turn=None)
        elif event == "standings":
            st["standings"] = data.get("rows", [])
        elif event == "bracket":
            st["bracket"] = data
        elif event == "status":
            was_paused = st["status"].get("paused")
            st["status"] = dict(data)
            if was_paused and not data.get("paused"):
                return True                   # resume: fresh turns/clocks (T06 constraint)
        return False

    # ------------------------------------------------------------------ SSE client
    def _subscribe(self, conn) -> tuple[_Client, bytes]:
        with self._lock:
            c = _Client(queue.Queue(self.max_queue), conn)
            self._clients.append(c)
            return c, _encode("snapshot", self._state)

    def _unsubscribe(self, c: _Client) -> None:
        with self._lock:
            if c in self._clients:
                self._clients.remove(c)

    @property
    def client_count(self) -> int:
        with self._lock:
            return len(self._clients)


def _make_handler(server: DisplayServer):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = SOCKET_TIMEOUT
        server_version = "arena"
        sys_version = ""

        def log_message(self, *args):
            pass

        def parse_request(self) -> bool:
            if len(self.raw_requestline) > MAX_REQUEST_LINE:
                self.requestline = ""
                self.request_version = "HTTP/1.1"
                self.command = ""
                self.send_error(414)
                return False
            return super().parse_request()

        def _refuse(self):
            body = b"method not allowed\n"
            self.send_response(405)
            self.send_header("Allow", "GET")
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            self.close_connection = True

        do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_HEAD = _refuse

        def _send(self, body: bytes, ctype: str, code: int = 200, html: bool = False):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Content-Type-Options", "nosniff")
            if html:
                self.send_header("Content-Security-Policy", CSP)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = urlsplit(self.path).path
            if path == "/events":
                return self._sse()
            if path == "/api/state":
                return self._send(json.dumps(server.state(), ensure_ascii=True).encode(),
                                  "application/json")
            f = self._static(path)
            if f is None:
                return self._send(b"not found\n", "text/plain", 404)
            ctype = _MIME.get(f.suffix.lower()) or mimetypes.guess_type(f.name)[0] \
                or "application/octet-stream"
            self._send(f.read_bytes(), ctype, html=f.suffix.lower() == ".html")

        def _static(self, path: str) -> Path | None:
            rel = unquote(path)
            if "\\" in rel or "\0" in rel:
                return None
            rel = rel.lstrip("/") or "index.html"
            parts = rel.split("/")
            if any(p in ("", ".", "..") or p.startswith(".") for p in parts):
                return None
            f = (server.web_root / rel).resolve()
            if server.web_root not in f.parents or not f.is_file():
                return None
            return f

        def _sse(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            client, first = server._subscribe(self.connection)
            try:
                self.wfile.write(b"retry: 2000\n\n" + first)
                self.wfile.flush()
                while not client.dead.is_set():
                    try:
                        msg = client.q.get(timeout=PING_EVERY)
                    except queue.Empty:
                        msg = b": ping\n\n"
                    if client.dead.is_set():
                        break
                    self.wfile.write(msg)
                    self.wfile.flush()
            except (OSError, ValueError):
                pass
            finally:
                server._unsubscribe(client)

    return Handler
