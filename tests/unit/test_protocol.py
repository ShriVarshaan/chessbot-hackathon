"""Wire-format tests for harness.protocol (PROTOCOL §3)."""
import pytest

from harness.protocol import MAX_LINE, ProtocolError, decode, encode, validate_reply


def test_max_line_value():
    assert MAX_LINE == 65536


# --- encode -------------------------------------------------------------------

def test_encode_is_compact_json_with_newline():
    assert encode({"t": "go", "id": 3, "moves": ["e2e4"]}) == b'{"t":"go","id":3,"moves":["e2e4"]}\n'


def test_encode_rejects_line_over_limit():
    with pytest.raises(ValueError):
        encode({"t": "x", "pad": "a" * MAX_LINE})


def test_encode_accepts_line_at_limit():
    # {"t":"x","p":"<pad>"} has 16 bytes of framing around the pad.
    line = encode({"t": "x", "p": "a" * (MAX_LINE - 16)})
    assert len(line) == MAX_LINE + 1
    assert line.endswith(b"\n")


# --- decode -------------------------------------------------------------------

def test_decode_roundtrip():
    assert decode(b'{"t":"move","id":7,"uci":"e2e4"}\n') == {"t": "move", "id": 7, "uci": "e2e4"}


def test_decode_without_newline():
    assert decode(b'{"t":"pong","id":1}') == {"t": "pong", "id": 1}


def _kind(line: bytes) -> str:
    with pytest.raises(ProtocolError) as exc:
        decode(line)
    return exc.value.kind


def test_decode_oversized_line():
    payload = b'{"t":"x","p":"' + b"a" * MAX_LINE + b'"}'
    assert _kind(payload + b"\n") == "oversized"


def test_decode_line_exactly_max_line_is_not_oversized():
    pad = MAX_LINE - 16
    line = b'{"t":"x","p":"' + b"a" * pad + b'"}'
    assert len(line) == MAX_LINE
    assert decode(line + b"\n")["t"] == "x"


def test_decode_bad_utf8():
    assert _kind(b'{"t":"\xff"}\n') == "malformed"


def test_decode_json_error():
    assert _kind(b'{"t":"move",\n') == "malformed"


def test_decode_deep_nesting_is_malformed_not_a_crash():
    depth = 30000
    assert _kind(b'{"t":"x","a":' + b"[" * depth + b"]" * depth + b"}\n") == "malformed"


def test_decode_non_object():
    assert _kind(b'["t","move"]\n') == "malformed"
    assert _kind(b'"move"\n') == "malformed"
    assert _kind(b"7\n") == "malformed"


def test_decode_missing_t():
    assert _kind(b'{"id":1}\n') == "malformed"


def test_decode_non_str_t():
    assert _kind(b'{"t":5}\n') == "malformed"


def test_decode_rejects_nan_constants():
    assert _kind(b'{"t":"x","v":NaN}\n') == "malformed"


def test_decode_huge_integer_is_malformed():
    assert _kind(b'{"t":"x","v":' + b"9" * 6000 + b"}\n") == "malformed"


def test_protocol_error_kind_attribute():
    err = ProtocolError("oversized")
    assert err.kind == "oversized"


# --- validate_reply -----------------------------------------------------------

def _invalid(msg, expected, expected_id):
    with pytest.raises(ProtocolError) as exc:
        validate_reply(msg, expected, expected_id)
    assert exc.value.kind == "malformed"


def test_validate_move_ok():
    validate_reply({"t": "move", "id": 4, "uci": "e2e4"}, {"move", "error"}, 4)


def test_validate_wrong_t():
    _invalid({"t": "pong", "id": 4}, {"move", "error"}, 4)


def test_validate_wrong_id():
    _invalid({"t": "move", "id": 3, "uci": "e2e4"}, {"move", "error"}, 4)


def test_validate_missing_id():
    _invalid({"t": "move", "uci": "e2e4"}, {"move", "error"}, 4)


def test_validate_bool_id_is_not_an_int():
    _invalid({"t": "move", "id": True, "uci": "e2e4"}, {"move"}, 1)


def test_validate_non_str_uci():
    _invalid({"t": "move", "id": 4, "uci": 1234}, {"move"}, 4)


def test_validate_missing_uci():
    _invalid({"t": "move", "id": 4}, {"move"}, 4)


def test_validate_pong():
    validate_reply({"t": "pong", "id": 9}, {"pong"}, 9)


def test_validate_ready():
    validate_reply({"t": "ready", "v": 1}, {"ready", "error"}, None)


def test_validate_ready_bad_version():
    _invalid({"t": "ready", "v": 2}, {"ready"}, None)
    _invalid({"t": "ready"}, {"ready"}, None)


def test_validate_ready_must_not_carry_an_id_when_none_expected():
    _invalid({"t": "ready", "v": 1, "id": 5}, {"ready"}, None)


def test_validate_error_ok():
    validate_reply({"t": "error", "id": 4, "kind": "exception", "msg": "boom"}, {"move", "error"}, 4)
    validate_reply({"t": "error", "id": None, "kind": "startup", "msg": "x"}, {"ready", "error"}, None)


def test_validate_error_unknown_kind():
    _invalid({"t": "error", "id": 4, "kind": "nope", "msg": ""}, {"move", "error"}, 4)


def test_validate_error_non_str_msg():
    _invalid({"t": "error", "id": 4, "kind": "crash", "msg": 5}, {"move", "error"}, 4)
    _invalid({"t": "error", "id": 4, "kind": "crash"}, {"move", "error"}, 4)
