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


def _lvl(n, p99, spread, removed=True):
    d = {"n": 10, "median": 1.0, "p95": 2.0, "p99": p99, "max": p99 + 1, "min": 0.1}
    return {"level": n, "moves": 10, "overhead_ms": d, "excess_ms": d, "ping_rtt_ms": d,
            "work_spread": {"max_over_min": spread, "cv": 0.05}, "all_removed": removed}


def test_recommend_picks_highest_level_meeting_targets():
    from arena.bench_timing import recommend
    rep = {"levels": [_lvl(4, 25.0, 1.1), _lvl(3, 9.0, 1.1), _lvl(2, 5.0, 1.05)]}
    n, why = recommend(rep)
    assert n == 3 and why[0].startswith("N=4: overcharge p99 25.0")
    assert recommend({"levels": [_lvl(4, 5.0, 1.4)]})[0] is None
    assert recommend({"levels": [_lvl(4, 5.0, 1.1, removed=False)]})[0] is None


def test_timing_report_from_games(tmp_path, capsys):
    import json
    from arena.cli import main
    g = tmp_path / "res" / "games"
    g.mkdir(parents=True)
    (g / "S1-B1-G1.json").write_text(json.dumps({
        "game_id": "S1-B1-G1", "cpu": 1, "termination": "time_forfeit", "detail": "white: used",
        "records": [{"charged": 0.5, "time_left_after": 0.1}, {"charged": 0.2,
                                                                "time_left_after": 5.0}],
        "ping_rtts": {"white": [0.002, 0.003]}, "allowance": {"white": 0.0025}}))
    md = tmp_path / "t.md"
    assert main(["--results", str(tmp_path / "res"), "timing-report", "--bench",
                 str(tmp_path / "none.json"), "--md", str(md)]) == 0
    text = md.read_text()
    assert "1 games, 2 bot moves" in text and "< 0.2 s on the clock: 1" in text
    assert "Time forfeits: 1" in text
