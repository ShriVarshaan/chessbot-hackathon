import subprocess
import tomllib
from pathlib import Path

import arena  # noqa: F401  (puts starter_kit on sys.path)
from arena.models import GameResult, TimeControl, Termination

REPO = Path(__file__).resolve().parents[2]


def test_harness_importable_with_protocol_version():
    import harness

    assert harness.PROTOCOL_VERSION == 1


def test_models_defaults_and_points():
    assert TimeControl() == TimeControl(30.0, 0.5)
    game = GameResult(
        game_id="G1", white="x", black="y", result="1/2-1/2",
        termination=Termination.STALEMATE, plies=10,
        white_time_left=10.0, black_time_left=10.0,
    )
    assert game.points("x") == 0.5


def test_arena_toml_defaults():
    with open(REPO / "arena.toml", "rb") as f:
        cfg = tomllib.load(f)
    assert cfg["run"]["parallel"] == 4
    assert cfg["time"]["base"] == 30.0
    assert cfg["time"]["increment"] == 0.5
    assert cfg["time"]["ply_cap"] == 150
    assert cfg["sandbox"]["pids_limit"] == 2


def test_gitignore_covers_runtime_artifacts():
    paths = ["results/x", "submissions/x", ".worktrees/x", "a.pgn", "t.db"]
    for p in paths:
        proc = subprocess.run(
            ["git", "check-ignore", "-q", p], cwd=REPO, capture_output=True
        )
        assert proc.returncode == 0, f"{p} is not ignored"
