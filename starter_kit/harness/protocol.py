"""JSON Lines wire format shared by the referee, the supervisor and the runner (PROTOCOL §3).

Standard library only: runner.py and supervisor.py load this file by path, so it must not
import `harness` or anything outside the standard library.
"""
from __future__ import annotations

import json

MAX_LINE = 65536  # bytes per line, excluding the terminating newline

ERROR_KINDS = frozenset({"startup", "exception", "bad_return", "crash"})


class ProtocolError(Exception):
    """A line or message that breaks the wire format. `kind` is "oversized" or "malformed"."""

    def __init__(self, kind: str, detail: str = ""):
        super().__init__(f"{kind}: {detail}" if detail else kind)
        self.kind = kind
        self.detail = detail


def encode(msg: dict) -> bytes:
    """Compact JSON plus newline. ValueError if the line would exceed MAX_LINE."""
    data = json.dumps(msg, separators=(",", ":"), allow_nan=False).encode("ascii") + b"\n"
    if len(data) - 1 > MAX_LINE:
        raise ValueError(f"encoded message is {len(data) - 1} bytes (max {MAX_LINE})")
    return data


def _reject_constant(name: str):
    raise ValueError(f"non-standard JSON constant {name}")


def decode(line: bytes) -> dict:
    """Parse one line (with or without its trailing newline) into a message dict."""
    body = line[:-1] if line.endswith(b"\n") else line
    if len(body) > MAX_LINE:
        raise ProtocolError("oversized", f"{len(body)} bytes")
    try:
        text = body.decode("utf-8")
        msg = json.loads(text, parse_constant=_reject_constant)
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        # json.JSONDecodeError and int-digit-limit errors are ValueErrors.
        raise ProtocolError("malformed", type(exc).__name__) from None
    if not isinstance(msg, dict):
        raise ProtocolError("malformed", "not an object")
    if not isinstance(msg.get("t"), str):
        raise ProtocolError("malformed", "missing or non-str 't'")
    return msg


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def validate_reply(msg: dict, expected: set[str], expected_id: int | None) -> None:
    """Check a decoded bot-side reply. Raises ProtocolError("malformed") on any violation.

    `expected_id=None` means the reply must carry no id (or a null id): `ready` and startup
    `error` replies.
    """
    t = msg.get("t")
    if t not in expected:
        raise ProtocolError("malformed", f"unexpected t={t!r:.40}")
    if expected_id is None:
        if msg.get("id") is not None:
            raise ProtocolError("malformed", "unexpected id")
    else:
        mid = msg.get("id")
        if not _is_int(mid) or mid != expected_id:
            raise ProtocolError("malformed", f"wrong or missing id (expected {expected_id})")
    if t == "move":
        if not isinstance(msg.get("uci"), str):
            raise ProtocolError("malformed", "uci is not a str")
    elif t == "ready":
        v = msg.get("v")
        if not _is_int(v) or v != 1:
            raise ProtocolError("malformed", "bad protocol version")
    elif t == "error":
        if msg.get("kind") not in ERROR_KINDS:
            raise ProtocolError("malformed", "unknown error kind")
        if not isinstance(msg.get("msg"), str):
            raise ProtocolError("malformed", "error msg is not a str")
