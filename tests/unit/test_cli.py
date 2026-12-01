"""Admin CLI (T10d) and config loading."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest

from arena.cli import _admin, _fresh, main
from arena.config import DEFAULTS, ConfigError, load_config
from arena.models import GameStatus
from arena.store import Store
from arena.tournament import Tournament

ROOT = Path(__file__).resolve().parents[2]
BOTS = ROOT / "tests" / "dummy_bots"
TEAMS = [("ga", "greedy_a"), ("gb", "greedy_b"), ("ra", "random_a"), ("rb", "random_b")]

SMALL = """
[tournament]
name = "CLI Cup"
seed = 5
swiss_rounds = 1
knockout_size = 2

[time]
ply_cap = 12
pace = 0.0
ping_count = 2

[run]
parallel = 2
"""


@pytest.fixture
def env(tmp_path):
    cfg_path = tmp_path / "arena.toml"
    cfg_path.write_text(SMALL, encoding="utf-8")
    results = tmp_path / "results"
    store = Store(results)
    t = Tournament(store, load_config(cfg_path))
    t.register([(tid, f"Team {tid.upper()}") for tid, _ in TEAMS])
    for tid, bot in TEAMS:
        store.set_snapshot(tid, str(BOTS / bot))
    store.close()
    return ["--config", str(cfg_path), "--results", str(results)], results


# ----------------------------------------------------------------------------- config

def test_config_defaults_without_a_file(tmp_path):
    cfg = load_config(tmp_path / "missing.toml")
    assert cfg == DEFAULTS and cfg is not DEFAULTS


def test_repo_arena_toml_loads_and_overlays():
    cfg = load_config(ROOT / "arena.toml")
    assert cfg["time"]["wake_allowance"] == 0.0005 and cfg["run"]["parallel"] == 4
    assert cfg["tournament"]["seed"] == 20261129


@pytest.mark.parametrize("body, msg", [
    ("[run]\nparallel = 9\n", "run.parallel"),
    ("[tournament]\nswiss_rounds = 0\n", "swiss_rounds"),
    ("[tournament]\nknockout_size = 6\n", "knockout_size"),
    ("[time]\npace = -1\n", "time.pace"),
    ("run = 3\n", "must be a table"),
    ("[run\n", "arena.toml"),
])
def test_config_validation(tmp_path, body, msg):
    p = tmp_path / "arena.toml"
    p.write_text(body, encoding="utf-8")
    with pytest.raises(ConfigError, match=msg):
        load_config(p)


def test_bad_config_exits_2(tmp_path, capsys):
    p = tmp_path / "arena.toml"
    p.write_text("[run]\nparallel = 0\n", encoding="utf-8")
    assert main(["--config", str(p), "status"]) == 2
    assert "run.parallel" in capsys.readouterr().err


# ----------------------------------------------------------------------------- commands

def test_status_without_a_tournament_is_an_error(tmp_path):
    with pytest.raises(SystemExit, match="no tournament"):
        main(["--results", str(tmp_path / "nothing"), "status"])


def test_admin_commands_queue_while_the_runner_is_down(env, capsys):
    base, results = env
    assert main(base + ["pause", "--wait", "0"]) == 0
    assert main(base + ["set-parallel", "3", "--wait", "0"]) == 0
    assert main(base + ["dq", "ga", "--reason", "copied", "--wait", "0"]) == 0
    out = capsys.readouterr().out
    assert out.count("queued as command") == 3
    main(base + ["status"])
    out = capsys.readouterr().out
    assert "pending command #1: pause" in out and "set_parallel {'n': 3}" in out
    names = [n for _, n, _ in Store(results).pending_commands()]
    assert names == ["pause", "set_parallel", "dq"]


def test_pause_now_maps_to_the_pause_now_command(env):
    base, results = env
    main(base + ["pause", "--now", "--wait", "0"])
    assert [n for _, n, _ in Store(results).pending_commands()] == ["pause_now"]


def test_admin_prints_the_runners_answer_and_exit_code(env, capsys):
    _, results = env
    store = Store(results)

    def runner():
        for _ in range(100):
            for cid, name, args in store.pending_commands():
                store.complete_command(cid, name != "rerun", f"did {name}")
            time.sleep(0.02)

    th = threading.Thread(target=runner, daemon=True)
    th.start()
    assert _admin(store, "resume", {}, 5.0) == 0
    assert _admin(store, "rerun", {"game_id": "x"}, 5.0) == 1
    assert capsys.readouterr().out.splitlines() == ["did resume", "did rerun"]


def test_unknown_game_or_team_is_rejected_before_queueing(env):
    base, results = env
    with pytest.raises(SystemExit, match="unknown game"):
        main(base + ["rerun", "S9-B9-G9", "--wait", "0"])
    with pytest.raises(SystemExit, match="unknown team"):
        main(base + ["dq", "nobody", "--reason", "x", "--wait", "0"])
    assert Store(results).pending_commands() == []


def test_set_parallel_range_is_checked_by_the_parser(env):
    base, _ = env
    with pytest.raises(SystemExit):
        main(base + ["set-parallel", "9"])


def test_start_refuses_without_snapshots(env):
    base, results = env
    store = Store(results)
    store._write("UPDATE teams SET snapshot=NULL WHERE team_id='ra'")
    with pytest.raises(SystemExit, match="no accepted submission for: ra"):
        main(base + ["start", "--no-display", "--unsafe-no-sandbox"])


@pytest.mark.slow
def test_start_runs_to_a_champion_then_status_and_export(env, capsys, tmp_path):
    base, results = env
    assert main(base + ["start", "--no-display", "--unsafe-no-sandbox", "--parallel", "2"]) == 0
    out = capsys.readouterr().out
    assert "champion:" in out and "[slot 1]" in out and "[slot 2]" in out
    store = Store(results)
    assert store.get_control()["parallel"] == 2
    assert all(st is GameStatus.DONE for _, st in store.games())

    main(base + ["status"])
    out = capsys.readouterr().out
    assert "phase: done" in out and "champion:" in out and "Team GA" in out
    main(base + ["status", "--json"])
    st = json.loads(capsys.readouterr().out)
    assert st["phase"] == "done" and st["champion"] and st["games"] == {"done": len(
        store.games())}

    assert main(base + ["export", "--out", str(tmp_path / "exp")]) == 0
    exp = tmp_path / "exp"
    assert {p.name for p in exp.iterdir()} == {"standings.json", "standings.csv",
                                               "bracket.json", "games.csv"}
    rows = (exp / "games.csv").read_text(encoding="utf-8").splitlines()
    assert rows[0].startswith("game_id,white,black,result") and len(rows) == 1 + len(
        store.results())
    assert json.loads((exp / "bracket.json").read_text())["matches"]

    # --fresh: start over keeping the teams; the old tournament is moved, not deleted
    store.close()
    _fresh(results)
    old = [p for p in results.iterdir() if p.name.startswith("old-")]
    assert len(old) == 1 and (old[0] / "tournament.db").exists()
    assert (old[0] / "pgn").is_dir() and (old[0] / "all_games.pgn").exists()
    fresh, before = Store(results), Store(old[0])
    assert fresh.games() == [] and fresh.results() == []
    assert [(t.team_id, t.snapshot) for t in fresh.teams()] == [
        (t.team_id, t.snapshot) for t in before.teams()]
    fresh.close()
    before.close()


# ----------------------------------------------------------------------------- review fixes

def test_a_second_start_on_a_live_results_dir_is_refused(env):
    from arena.runlock import RunnerLock
    base, results = env
    with RunnerLock(results):
        with pytest.raises(SystemExit, match="already running"):
            main(base + ["start", "--no-display", "--unsafe-no-sandbox"])
        with pytest.raises(SystemExit, match="already running"):
            main(base + ["start", "--fresh", "--no-display", "--unsafe-no-sandbox"])
    assert not [p for p in results.iterdir() if p.name.startswith("old-")]   # nothing moved
    lock = RunnerLock(results).acquire()          # released again: the next start may run
    lock.release()


def test_console_lines_are_single_line_and_printable(capsys):
    from arena.cli import console_sink, one_line
    assert one_line("a\nb\x1b[31mc\r") == "a b [31mc "
    console_sink("game_end", {"slot": 0, "game_id": "G", "result": "1-0",
                              "termination": "exception", "detail": "boom\nFAKE LINE"})
    console_sink("game_start", {"slot": 0, "game_id": "G", "white": {"name": "W\x07"},
                                "black": {"name": "B\nx"}})
    out = capsys.readouterr().out
    assert len(out.splitlines()) == 2 and "\x07" not in out and "\x1b" not in out


def test_export_guards_csv_formulas(env, tmp_path):
    from arena.cli import _cell
    assert _cell("=HYPERLINK(1)") == "'=HYPERLINK(1)" and _cell("@x") == "'@x"
    assert _cell("Team A") == "Team A" and _cell(3.5) == 3.5


@pytest.mark.parametrize("name", ["x" * 41, "two\nlines", "bell\x07", "esc\x1b[2J"])
def test_register_rejects_unprintable_or_long_names(tmp_path, name):
    from arena.tournament import TournamentError
    t = Tournament(Store(tmp_path / "r"), load_config(None))
    with pytest.raises(TournamentError, match="printable"):
        t.register([("a", name), ("b", "Fine")])
