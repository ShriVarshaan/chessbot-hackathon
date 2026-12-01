"""T14 commands: export-kit and demo (the dry run is exercised by M9 itself)."""
from __future__ import annotations

import zipfile
from pathlib import Path

from arena.cli import DEMO_TEAMS, main
from arena.store import Store

ROOT = Path(__file__).resolve().parents[2]


def test_export_kit_without_vendor(tmp_path):
    out = tmp_path / "kit.zip"
    assert main(["export-kit", "--out", str(out), "--no-vendor"]) == 0
    names = zipfile.ZipFile(out).namelist()
    for need in ("bot.py", "play.py", "check.py", "README.md", "requirements.txt",
                 "harness/game.py", "harness/rules.py", "bots/random_bot/bot.py"):
        assert "starter_kit/" + need in names
    assert not any("__pycache__" in n or n.endswith(".pyc") for n in names)
    assert all(n.startswith("starter_kit/") for n in names)


def test_export_kit_with_given_wheel(tmp_path):
    wheel = tmp_path / "chess-1.11.2-py3-none-any.whl"
    wheel.write_bytes(b"fake")
    out = tmp_path / "kit.zip"
    assert main(["export-kit", "--out", str(out), "--wheel", str(wheel)]) == 0
    assert "starter_kit/vendor/chess-1.11.2-py3-none-any.whl" in zipfile.ZipFile(out).namelist()


def test_demo_runs_a_tiny_tournament(tmp_path, capsys):
    cfg = tmp_path / "arena.toml"
    cfg.write_text('[tournament]\nname = "T"\nswiss_rounds = 1\nknockout_size = 2\n'
                   '[time]\nply_cap = 8\npace = 0.0\nping_count = 2\n', encoding="utf-8")
    res = tmp_path / "demo"
    args = ["--config", str(cfg), "--results", str(res), "demo", "--no-display",
            "--unsafe-no-sandbox", "--parallel", "4"]
    assert main(args) == 0
    out = capsys.readouterr().out
    assert "champion:" in out and "set-parallel" in out
    s = Store(res)
    assert len(s.teams()) == len(DEMO_TEAMS) and all(t.snapshot for t in s.teams())
    s.close()
    assert main(args) == 0                    # a second demo moves the first one aside
    assert list(res.glob("old-*"))
