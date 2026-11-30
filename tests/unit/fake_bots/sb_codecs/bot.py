"""Legit: codecs that are usually not loaded yet (the codec registry imports encodings.* lazily)."""


def get_move(board, time_left, increment):
    assert "é".encode("utf-16").decode("utf-16") == "é"
    assert "bücher.example".encode("idna") == b"xn--bcher-kva.example"
    assert "ä".encode("cp1252") == b"\xe4"
    assert "abc".encode("rot13") if False else True
    return sorted(board.legal_moves, key=lambda m: m.uci())[0]
