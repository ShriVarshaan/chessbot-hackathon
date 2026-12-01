"""Organiser submission checker (T11): import safety, snapshots, smoke reports."""
from __future__ import annotations

import io
import json
import os
import shutil
import stat
import sys
import zipfile
from pathlib import Path

import pytest

from arena.checker import (CheckReport, SubmissionError, check_all, check_team, content_hash,
                           describe_loss, import_submission)
from arena.config import load_config
from arena.store import Store

ROOT = Path(__file__).resolve().parents[2]
KIT_BOTS = ROOT / "starter_kit" / "bots"
DUMMY = ROOT / "tests" / "dummy_bots"


class PlainFactory:
    def __call__(self, snapshot_dir, cpu, run_id, game_id, color):
        from harness.transport import SubprocessTransport, runner_command
        return SubprocessTransport(runner_command(snapshot_dir))


@pytest.fixture
def env(tmp_path):
    cfg = load_config(None)
    cfg["run"]["submissions_dir"] = str(tmp_path / "submissions")
    cfg["time"]["ping_count"] = 2
    store = Store(tmp_path / "results")
    yield store, cfg, tmp_path
    store.close()


def _zip(path: Path, entries: dict[str, bytes], symlinks: tuple[str, ...] = ()) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
        for name in symlinks:
            info = zipfile.ZipInfo(name)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(info, "/etc/passwd")
    return path


BOT = (KIT_BOTS / "greedy_bot" / "bot.py").read_bytes()


# ----------------------------------------------------------------------------- import

def test_import_from_folder(env):
    store, cfg, tmp = env
    d = import_submission(KIT_BOTS / "greedy_bot", "alpha", "Alpha Team", store, cfg)
    assert (d / "bot.py").read_bytes() == BOT
    assert [(t.team_id, t.name) for t in store.teams()] == [("alpha", "Alpha Team")]


def test_import_from_zip_and_replace(env):
    store, cfg, tmp = env
    z = _zip(tmp / "a.zip", {"bot.py": BOT, "helpers.py": b"X = 1\n"})
    d = import_submission(z, "alpha", "Alpha", store, cfg)
    assert sorted(p.name for p in d.iterdir()) == ["bot.py", "helpers.py"]
    z2 = _zip(tmp / "b.zip", {"bot.py": BOT})
    d = import_submission(z2, "alpha", "Alpha", store, cfg)
    assert sorted(p.name for p in d.iterdir()) == ["bot.py"]
    assert len(store.teams()) == 1


def test_single_top_folder_is_unwrapped_and_junk_skipped(env):
    store, cfg, tmp = env
    z = _zip(tmp / "a.zip", {"mybot/bot.py": BOT, "mybot/eval.py": b"V = 2\n",
                             "__MACOSX/mybot/._bot.py": b"junk",
                             "mybot/__pycache__/x.pyc": b"junk"})
    d = import_submission(z, "beta", "Beta", store, cfg)
    assert sorted(p.name for p in d.iterdir()) == ["bot.py", "eval.py"]


@pytest.mark.parametrize("name", ["../x.py", "a/../../x.py", "/abs.py", "C:/win.py",
                                  "..\\evil.py"])
def test_zip_escape_paths_rejected(env, name):
    store, cfg, tmp = env
    z = _zip(tmp / "a.zip", {"bot.py": BOT, name: b"x = 1\n"})
    with pytest.raises(SubmissionError):
        import_submission(z, "gamma", "Gamma", store, cfg)
    assert not (tmp / "submissions" / "gamma").exists()
    assert not (tmp / "x.py").exists() and store.teams() == []


def test_zip_symlink_rejected(env):
    store, cfg, tmp = env
    z = _zip(tmp / "a.zip", {"bot.py": BOT}, symlinks=("link.py",))
    with pytest.raises(SubmissionError, match="symlink"):
        import_submission(z, "gamma", "Gamma", store, cfg)


def test_zip_bomb_rejected_by_streaming(env):
    store, cfg, tmp = env
    z = tmp / "bomb.zip"
    _zip(z, {"bot.py": BOT, "pad.py": b"#" * (3 * 1024 * 1024)})
    # Highly compressible: tiny on disk, over the limit once inflated. The limit is enforced on
    # bytes actually read (a lying header can only shorten what zipfile yields, never extend it).
    with zipfile.ZipFile(z) as zf:
        info = zf.getinfo("pad.py")
    assert info.file_size > 1024 * 1024 and info.compress_size < 100_000
    with pytest.raises(SubmissionError, match="more than"):
        import_submission(z, "delta", "Delta", store, cfg)
    assert not (tmp / "submissions" / "delta").exists()


def test_nested_zip_rejected(env):
    store, cfg, tmp = env
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, "w") as zf:
        zf.writestr("bot.py", BOT)
    z = _zip(tmp / "a.zip", {"bot.py": BOT, "more.zip": inner.getvalue()})
    with pytest.raises(SubmissionError, match="nested"):
        import_submission(z, "eps", "Eps", store, cfg)
    z = _zip(tmp / "b.zip", {"bot.py": BOT, "data.py": inner.getvalue()})
    with pytest.raises(SubmissionError, match="nested"):
        import_submission(z, "eps", "Eps", store, cfg)


def test_too_many_entries_rejected(env):
    store, cfg, tmp = env
    z = _zip(tmp / "a.zip", {"bot.py": BOT, **{f"m{i}.py": b"" for i in range(60)}})
    with pytest.raises(SubmissionError, match="files|entries"):
        import_submission(z, "zeta", "Zeta", store, cfg)


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
def test_folder_with_symlink_rejected(env):
    store, cfg, tmp = env
    src = tmp / "src"
    src.mkdir()
    (src / "bot.py").write_bytes(BOT)
    os.symlink("/etc/passwd", src / "leak.py")
    with pytest.raises(SubmissionError, match="symlink"):
        import_submission(src, "eta", "Eta", store, cfg)


def test_bad_team_id_and_name(env):
    store, cfg, tmp = env
    with pytest.raises(SubmissionError):
        import_submission(KIT_BOTS / "greedy_bot", "Bad Id", "x", store, cfg)
    with pytest.raises(SubmissionError):
        import_submission(KIT_BOTS / "greedy_bot", "ok", "line\nbreak", store, cfg)


# ----------------------------------------------------------------------------- hash

def test_sha_is_stable_and_content_sensitive(tmp_path):
    a = tmp_path / "a"
    a.mkdir()
    (a / "bot.py").write_bytes(BOT)
    (a / "h.py").write_text("X = 1\n")
    h1 = content_hash(a)
    assert content_hash(a) == h1
    b = tmp_path / "b"
    shutil.copytree(a, b)
    assert content_hash(b) == h1
    (b / "h.py").write_text("X = 2\n")
    assert content_hash(b) != h1
    (a / "__pycache__").mkdir()
    (a / "__pycache__" / "h.pyc").write_bytes(b"x")
    assert content_hash(a) == h1


# ----------------------------------------------------------------------------- check_team

def test_check_greedy_passes(env):
    store, cfg, tmp = env
    import_submission(KIT_BOTS / "greedy_bot", "greedy", "Greedy", store, cfg)
    rep = check_team("greedy", store, cfg, transport_factory=PlainFactory())
    assert rep.ok, rep.to_text()
    assert rep.findings == [] and len(rep.games) == 2
    assert [g["color"] for g in rep.games] == ["white", "black"]
    assert [g["opening"] for g in rep.games] == [0, 10]
    snap = Path(rep.snapshot)
    assert snap.name.startswith(f"greedy-{rep.sha8}") and len(snap.name) == len("greedy-") + 16 and (snap / "bot.py").read_bytes() == BOT
    assert not (snap / "bot.py").stat().st_mode & 0o222          # read-only (root ignores os.access)
    if sys.platform != "win32":
        assert stat.S_IMODE((snap / "bot.py").stat().st_mode) == 0o444
        assert stat.S_IMODE(snap.stat().st_mode) == 0o555
    assert {t.team_id: t.snapshot for t in store.teams()}["greedy"] == rep.snapshot
    checks = tmp / "results" / "checks"
    assert json.loads((checks / "greedy.json").read_text())["ok"] is True
    text = (checks / "greedy.txt").read_text()
    assert text.startswith("PASS") and "Python 3.12" in text and "slowest" in text
    # idempotent: a second check reuses the same snapshot
    rep2 = check_team("greedy", store, cfg, transport_factory=PlainFactory())
    assert rep2.snapshot == rep.snapshot


def test_check_banned_import_fails_without_games(env):
    store, cfg, tmp = env
    src = tmp / "sub"
    src.mkdir()
    (src / "bot.py").write_text("import subprocess\nimport chess\n\n"
                                "def get_move(board, time_left):\n"
                                "    return next(iter(board.legal_moves))\n")
    import_submission(src, "bad", "Bad", store, cfg)
    rep = check_team("bad", store, cfg, transport_factory=PlainFactory())
    assert not rep.ok and rep.games == [] and rep.snapshot is None
    assert any(f.rule == "IMPORT_NOT_ALLOWED" for f in rep.findings)
    assert store.teams()[0].snapshot is None
    text = rep.to_text()
    assert text.startswith("FAIL") and "bot.py" in text and "line 1" in text


def test_check_crasher_fails_with_exception(env):
    store, cfg, tmp = env
    import_submission(DUMMY / "crasher", "crash", "Crash", store, cfg)
    rep = check_team("crash", store, cfg, transport_factory=PlainFactory())
    assert not rep.ok
    assert any(g["termination"] == "exception" and g["fault"] for g in rep.games)
    g = next(g for g in rep.games if g["fault"])
    assert "exception on move 5" in g["detail"]
    assert g["stderr_tail"] or "RuntimeError" in g["detail"]


def test_check_illegal_mover_fails(env):
    store, cfg, tmp = env
    import_submission(DUMMY / "illegal_mover", "ill", "Ill", store, cfg)
    rep = check_team("ill", store, cfg, transport_factory=PlainFactory())
    assert not rep.ok
    g = next(g for g in rep.games if g["fault"])
    assert g["termination"] == "illegal_move" and "which is illegal here" in g["detail"]


def test_allow_unchecked_runs_games(env):
    store, cfg, tmp = env
    import_submission(DUMMY / "banned_imports", "banned", "Banned", store, cfg)
    rep = check_team("banned", store, cfg, transport_factory=PlainFactory(),
                     allow_unchecked=True)
    assert rep.findings and len(rep.games) == 2
    assert rep.to_json()["unchecked"] is True
    assert rep.snapshot is None and store.teams()[0].snapshot is None   # never admitted
    assert "NOT admitted" in rep.to_text()
    assert rep.ok == (not any(g["fault"] for g in rep.games))


def test_check_without_import(env):
    store, cfg, tmp = env
    rep = check_team("ghost", store, cfg, transport_factory=PlainFactory())
    assert not rep.ok and rep.findings[0].rule == "NO_SUBMISSION"


def test_check_all_runs_every_imported_team(env):
    store, cfg, tmp = env
    import_submission(KIT_BOTS / "greedy_bot", "g1", "G1", store, cfg)
    import_submission(KIT_BOTS / "random_bot", "r1", "R1", store, cfg)
    seen = []
    reps = check_all(store, cfg, parallel=2, transport_factory=PlainFactory(),
                     on_report=lambda r: seen.append(r.team_id))
    assert [r.team_id for r in reps] == [t.team_id for t in store.teams()]
    assert all(r.ok for r in reps) and sorted(seen) == ["g1", "r1"]


# ----------------------------------------------------------------------------- wording

def test_describe_loss_wording():
    fen = "8/4P3/8/8/8/8/k7/7K w - - 0 1"
    d = describe_loss("illegal_move", f"white: illegal move 'e7e8' in {fen}", 3, False)
    assert "returned e7e8, which is illegal here" in d and "promotion" in d
    d = describe_loss("time_forfeit", "black: used 31.234 s with 30.000 s left", 22, False)
    assert d == "your bot ran out of time on move 23 (it used 31.2 s)"
    assert "out of memory" in describe_loss("crash", "white: process exited", 1, True)


def test_report_text_is_capped():
    from harness.rules import Finding
    rep = CheckReport("t", False, findings=[Finding("X", "bot.py", i, "m" * 200, "h" * 200)
                                            for i in range(200)])
    assert len(rep.to_text()) < 13000


# ----------------------------------------------------------------------------- CLI

def test_cli_import_and_check(tmp_path, capsys):
    from arena.cli import main
    cfg = tmp_path / "arena.toml"
    cfg.write_text(f'[run]\nsubmissions_dir = "{(tmp_path / "subs").as_posix()}"\n'
                   '[time]\nping_count = 2\n', encoding="utf-8")
    base = ["--config", str(cfg), "--results", str(tmp_path / "results")]
    assert main(base + ["import", str(KIT_BOTS / "greedy_bot"), "--team", "g1",
                        "--name", "Greedy One"]) == 0
    z = _zip(tmp_path / "bad.zip", {"bot.py": BOT, "../up.py": b""})
    assert main(base + ["import", str(z), "--team", "g2"]) == 1
    assert "REJECTED" in capsys.readouterr().err
    assert main(base + ["check", "g1", "--unsafe-no-sandbox"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("PASS") and "1/1 passed" in out
    with pytest.raises(SystemExit, match="unknown team"):
        main(base + ["check", "nope", "--unsafe-no-sandbox"])


def test_escape_codes_in_names_rejected_or_sanitised(env):
    store, cfg, tmp = env
    z = _zip(tmp / "a.zip", {"bot.py": BOT, "\x1b]52;c;ZWNobw==\x07\x1b[2J.py": b"x = 1\n"})
    with pytest.raises(SubmissionError, match="unusable"):
        import_submission(z, "esc", "Esc", store, cfg)
    from harness.rules import Finding
    rep = CheckReport("t", False, findings=[Finding("BAD_FILENAME", "\x1b[2Jx.py", 0,
                                                    "bad \x1b]52;c;x\x07 name", "rename")])
    assert "\x1b" not in rep.to_text() and "\x07" not in rep.to_text()
    assert "\x1b" not in json.dumps(rep.to_json(), ensure_ascii=False)


def test_corrupt_zip_is_a_clean_rejection(env):
    store, cfg, tmp = env
    z = _zip(tmp / "a.zip", {"bot.py": BOT * 20})
    data = bytearray(z.read_bytes())
    i = data.index(b"bot.py") + 6 + 40          # inside the deflate stream
    data[i:i + 30] = b"\xff" * 30
    z.write_bytes(bytes(data))
    with pytest.raises(SubmissionError):
        import_submission(z, "corrupt", "C", store, cfg)
    assert not [p for p in (tmp / "submissions").iterdir() if p.name.startswith(".")]


def test_trailing_dot_names_rejected(env):
    store, cfg, tmp = env
    z = _zip(tmp / "a.zip", {"bot.py": BOT, "a/.../x.py": b""})
    with pytest.raises(SubmissionError):
        import_submission(z, "dots", "D", store, cfg)


def test_check_refused_after_start(env, tmp_path):
    from arena.cli import main
    cfg_path = tmp_path / "c.toml"
    cfg_path.write_text(f'[run]\nsubmissions_dir = "{(tmp_path / "s").as_posix()}"\n',
                        encoding="utf-8")
    base = ["--config", str(cfg_path), "--results", str(tmp_path / "r")]
    assert main(base + ["import", str(KIT_BOTS / "greedy_bot"), "--team", "g1"]) == 0
    from arena.runlock import RunnerLock
    lock = RunnerLock(tmp_path / "r").acquire()
    try:
        with pytest.raises(SystemExit, match="force-midevent"):
            main(base + ["check", "g1", "--unsafe-no-sandbox"])
    finally:
        lock.release()
