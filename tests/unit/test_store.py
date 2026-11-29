import multiprocessing as mp
import os
import sys
import threading

import pytest

from arena.models import (
    GameResult, GameSpec, GameStatus, Stage, Team, TimeControl, Termination,
)
from arena.store import Store, StoreError


def spec(gid, stage=Stage.SWISS, rnd=1, white="a", black="b", **kw):
    return GameSpec(game_id=gid, stage=stage, round=rnd, match_id=gid.split("-G")[0],
                    white=white, black=black, opening_index=0, **kw)


def result(gid, res="1-0", white="a", black="b", term=Termination.CHECKMATE):
    return GameResult(game_id=gid, white=white, black=black, result=res,
                      termination=term, plies=40, white_time_left=12.5,
                      black_time_left=3.25, detail="d")


def test_round_trip_teams_games_results_rounds(tmp_path):
    s = Store(tmp_path)
    s.add_team(Team("a", "Alpha", 2))
    s.add_team(Team("b", "Beta", 1))
    s.add_team(Team("a", "Alpha2", 3))  # upsert
    s.set_snapshot("a", "/snap/a")
    teams = {t.team_id: t for t in s.teams()}
    assert teams["a"] == Team("a", "Alpha2", 3, "/snap/a")
    assert teams["b"].snapshot is None
    s.set_disqualified("b", "cheated")
    assert s.disqualified() == {"b": "cheated"}
    assert [t.team_id for t in s.teams(include_dq=False)] == ["a"]

    g = GameSpec("QF1-G2", Stage.QF, 1, "QF1", "a", "b", 3, TimeControl(10.0, 0.25),
                 TimeControl(20.0, 1.0), 99, True)
    s.add_games([g, spec("S1-P1-G1")])
    s.add_games([g])  # duplicate ignored
    assert s.game("QF1-G2") == g
    allg = s.games()
    assert [x[0].game_id for x in allg] == ["QF1-G2", "S1-P1-G1"]
    assert allg[0][1] is GameStatus.QUEUED
    assert [x[0].game_id for x in s.games(stage=Stage.SWISS)] == ["S1-P1-G1"]
    assert [x[0].game_id for x in s.games(round=1, status=GameStatus.QUEUED)] == \
        ["QF1-G2", "S1-P1-G1"]

    s.record_result(result("S1-P1-G1"), "1. e4 *\n", {"moves": ["e2e4"]})
    assert s.results() == [result("S1-P1-G1")]
    assert s.games(status=GameStatus.DONE)[0][0].game_id == "S1-P1-G1"
    assert (tmp_path / "pgn" / "S1-P1-G1.pgn").read_text() == "1. e4 *\n"
    assert "1. e4 *" in (tmp_path / "all_games.pgn").read_text()
    assert (tmp_path / "games" / "S1-P1-G1.json").read_text().count("e2e4") == 1
    with pytest.raises(StoreError):
        s.record_result(result("S1-P1-G1"), "x", {})

    s.save_round(Stage.SWISS, 1, {"p": [1]})
    assert s.load_round(Stage.SWISS, 1) == {"p": [1]}
    assert s.load_round(Stage.SF, 2) is None
    assert s.rounds() == [(Stage.SWISS, 1, {"p": [1]})]
    s.close()


def test_claim_next_fifo_and_running(tmp_path):
    s = Store(tmp_path)
    s.add_games([spec("G%d-G1" % i) for i in range(3)])
    got = s.claim_next(2)
    assert [g.game_id for g in got] == ["G0-G1", "G1-G1"]
    assert [g.game_id for g in s.claim_next()] == ["G2-G1"]
    assert s.claim_next() == []
    assert s.requeue_running() == 3
    assert s.game("G0-G1") and s.games()[0][1] is GameStatus.QUEUED


def _claimer(path, n, out):
    st = Store(path)
    mine = []
    while True:
        g = st.claim_next()
        if not g:
            break
        mine.append(g[0].game_id)
    st.close()
    out.extend(mine)


def test_claim_next_atomic_threads(tmp_path):
    Store(tmp_path).add_games([spec("G%03d-G1" % i) for i in range(60)])
    outs = [[], []]
    ths = [threading.Thread(target=_claimer, args=(tmp_path, 0, o)) for o in outs]
    [t.start() for t in ths]
    [t.join() for t in ths]
    allc = outs[0] + outs[1]
    assert len(allc) == 60 and len(set(allc)) == 60


def _proc_claimer(path, q):
    out = []
    _claimer(path, 0, out)
    q.put(out)


def test_claim_next_atomic_processes(tmp_path):
    Store(tmp_path).add_games([spec("G%03d-G1" % i) for i in range(40)])
    ctx = mp.get_context("spawn")
    q = ctx.Queue()
    ps = [ctx.Process(target=_proc_claimer, args=(str(tmp_path), q)) for _ in range(2)]
    [p.start() for p in ps]
    res = [q.get(timeout=120) for _ in ps]
    [p.join() for p in ps]
    allc = res[0] + res[1]
    assert len(allc) == 40 and len(set(allc)) == 40


def test_crash_between_files_and_db_commit(tmp_path, monkeypatch):
    s = Store(tmp_path)
    s.add_games([spec("G1-G1")])
    s.claim_next()

    def boom(*a, **k):
        raise RuntimeError("crash")
    monkeypatch.setattr(Store, "_db_record", boom)
    with pytest.raises(RuntimeError):
        s.record_result(result("G1-G1"), "first\n", {"v": 1})
    monkeypatch.undo()
    assert (tmp_path / "pgn" / "G1-G1.pgn").exists()
    s.close()

    s2 = Store(tmp_path)
    assert s2.games()[0][1] is GameStatus.RUNNING
    assert s2.results() == []
    assert s2.requeue_running() == 1
    s2.claim_next()
    s2.record_result(result("G1-G1"), "second\n", {"v": 2})
    assert (tmp_path / "pgn" / "G1-G1.pgn").read_text() == "second\n"
    assert '"v": 2' in (tmp_path / "games" / "G1-G1.json").read_text()
    assert s2.games()[0][1] is GameStatus.DONE


def test_mark_aborted_retries_then_needs_admin_and_requeue(tmp_path):
    s = Store(tmp_path)
    s.add_games([spec("G1-G1")])
    s.claim_next()
    assert s.mark_aborted("G1-G1", "infra") is GameStatus.QUEUED
    s.claim_next()
    assert s.mark_aborted("G1-G1", "infra") is GameStatus.QUEUED
    s.claim_next()
    assert s.mark_aborted("G1-G1", "infra") is GameStatus.NEEDS_ADMIN
    assert s.games()[0][1] is GameStatus.NEEDS_ADMIN
    assert s.claim_next() == []
    s.requeue("G1-G1")
    assert s.games()[0][1] is GameStatus.QUEUED
    # retry counter reset by requeue
    s.claim_next()
    assert s.mark_aborted("G1-G1", "infra") is GameStatus.QUEUED


def test_void_requeue_new_result_keeps_history(tmp_path):
    s = Store(tmp_path)
    s.add_games([spec("G1-G1")])
    s.claim_next()
    s.record_result(result("G1-G1", "1-0"), "p1\n", {})
    s.void_game("G1-G1", "rerun")
    assert s.games()[0][1] is GameStatus.VOID
    assert s.results() == []
    assert [r.result for r in s.results(include_void=True)] == ["1-0"]
    s.requeue("G1-G1")
    s.claim_next()
    s.record_result(result("G1-G1", "0-1"), "p2\n", {})
    assert [r.result for r in s.results()] == ["0-1"]
    assert [r.result for r in s.results(include_void=True)] == ["1-0", "0-1"]


def test_save_round_first_write_wins(tmp_path):
    s = Store(tmp_path)
    s.save_round(Stage.QF, 1, {"v": 1})
    s.save_round(Stage.QF, 1, {"v": 2})
    assert s.load_round(Stage.QF, 1) == {"v": 1}


def test_commands_fifo_across_instances_and_control(tmp_path):
    a, b = Store(tmp_path), Store(tmp_path)
    i1 = a.enqueue_command("pause", {})
    i2 = a.enqueue_command("parallel", {"n": 3})
    assert [(c[0], c[1], c[2]) for c in b.pending_commands()] == \
        [(i1, "pause", {}), (i2, "parallel", {"n": 3})]
    b.complete_command(i1, True, "ok")
    assert [c[0] for a_ in [a] for c in a_.pending_commands()] == [i2]
    c = a.get_control()
    assert c["paused"] is False and c["parallel"] is None and c["run_id"]
    b.set_control(paused=True, parallel=4, phase="swiss")
    c = a.get_control()
    assert (c["paused"], c["parallel"], c["phase"]) == (True, 4, "swiss")
    a.log_event("x", {"k": 1})


def test_drvfs_guard(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(os.path, "realpath", lambda p: "/mnt/c/Users/x/results")
    with pytest.raises(StoreError, match="drvfs"):
        Store(tmp_path / "r")
    assert not (tmp_path / "r").exists()
    monkeypatch.undo()
    Store(tmp_path / "ok", allow_drvfs=True).close()
