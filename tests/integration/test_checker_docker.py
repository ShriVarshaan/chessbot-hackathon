"""Submission checker in the real sandbox (T11). Run in WSL: pytest -m docker."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from arena.checker import check_team, import_submission
from arena.config import load_config
from arena.scheduler import DockerFactory
from arena.store import Store

pytestmark = [pytest.mark.docker,
              pytest.mark.skipif(sys.platform == "win32", reason="the event topology is Linux")]

ROOT = Path(__file__).resolve().parents[2]
DUMMY = ROOT / "tests" / "dummy_bots"


def _checker_containers() -> list[str]:
    out = subprocess.run(["docker", "ps", "-a", "--format", "{{.Labels}}", "--filter",
                          "label=arena.managed=1"], capture_output=True, text=True,
                         timeout=30, check=True)
    return [line for line in out.stdout.splitlines() if "arena.run=check-" in line]


@pytest.fixture(scope="module")
def image():
    from arena.sandbox.build import ensure_image
    return ensure_image(allow_build=False)


@pytest.fixture
def env(tmp_path, image):
    cfg = load_config(None)
    cfg["run"]["submissions_dir"] = str(tmp_path / "submissions")
    store = Store(tmp_path / "results")
    yield store, cfg
    store.close()


@pytest.mark.parametrize("bot,team,ok,termination", [
    (ROOT / "starter_kit" / "bots" / "greedy_bot", "greedy", True, None),
    (DUMMY / "memory_hog", "hog", False, "crash"),
    (DUMMY / "infinite_loop", "loop", False, "time_forfeit"),
])
def test_check_in_sandbox(env, image, bot, team, ok, termination):
    store, cfg = env
    import_submission(bot, team, team, store, cfg)
    rep = check_team(team, store, cfg, transport_factory=DockerFactory(image))
    assert rep.ok is ok, rep.to_text()
    if termination:
        g = next(g for g in rep.games if g["fault"])
        assert g["termination"] == termination
        if team == "hog":
            assert "memory" in g["detail"]
    assert all(g["cleanup_ok"] for g in rep.games)
    assert _checker_containers() == []
