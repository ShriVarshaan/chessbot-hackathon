import pytest

from arena.bench_timing import _bot_times, _dist_ms, _q


def test_bot_times_parses_only_bench_lines():
    tail = "noise\nBENCH 0 0.010000 0.008000\nBENCH x\nBENCH 2 0.020000 0.015000\n"
    assert _bot_times(tail) == {0: (0.010, 0.008), 2: (0.020, 0.015)}


def test_quantiles_and_distribution_in_ms():
    xs = [i / 1000 for i in range(1, 101)]          # 1..100 ms
    assert _q(xs, 0.0) == 0.001 and _q(xs, 1.0) == 0.100
    d = _dist_ms(xs)
    assert d["n"] == 100 and d["max"] == pytest.approx(100.0) and d["min"] == pytest.approx(1.0)
    assert d["median"] == pytest.approx(50.5) and d["p99"] == pytest.approx(99.0)
    assert _dist_ms([]) == {"n": 0}
