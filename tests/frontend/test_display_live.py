"""The display against a real (mini) tournament: Scheduler -> DisplayServer.sink -> browser.

Bots run as plain subprocesses (no Docker), so this runs on Windows and Linux.
"""
from __future__ import annotations

import os
import threading
from pathlib import Path

import pytest

pytestmark = pytest.mark.slow
sync_api = pytest.importorskip("playwright.sync_api")

from arena.cli import _no_sweep, _PlainFactory  # noqa: E402
from arena.scheduler import Scheduler  # noqa: E402
from arena.server import DisplayServer  # noqa: E402
from arena.store import Store  # noqa: E402
from arena.tournament import Tournament  # noqa: E402

BOTS = Path(__file__).resolve().parents[1] / "dummy_bots"
TEAMS = [("ga", "greedy_a", "Greedy Alpha"), ("gb", "greedy_b", "Greedy Beta"),
         ("ra", "random_a", "Random Alpha"), ("rb", "random_b", "Random Beta")]
CFG = {"tournament": {"name": "Live Cup", "seed": 7, "swiss_rounds": 1, "knockout_size": 2},
       "time": {"base": 30.0, "increment": 0.5, "ply_cap": 40, "pace": 0.05, "ping_count": 2},
       "run": {"parallel": 2, "max_retries": 2}}


@pytest.fixture
def live(tmp_path):
    store = Store(tmp_path / "results")
    t = Tournament(store, CFG)
    t.register([(tid, name) for tid, _, name in TEAMS])
    for tid, bot, _ in TEAMS:
        store.set_snapshot(tid, str(BOTS / bot))
    server = DisplayServer(None, port=0)
    sched = Scheduler(store, t, CFG, transport_factory=_PlainFactory(), event_sink=server.sink,
                      ncpu=os.cpu_count() or 4, sweeper=_no_sweep)
    server.snapshot_fn = sched.snapshot
    server.start()
    th = threading.Thread(target=sched.run, daemon=True)
    th.start()
    yield server, t, th
    sched.stop()
    th.join(timeout=60)
    server.stop()
    store.close()


def test_live_tournament_on_the_display(live):
    server, t, th = live
    with sync_api.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(headless=True)
        except Exception as e:  # chromium not installed
            pytest.skip("chromium unavailable: %s" % e)
        page = browser.new_page(viewport={"width": 1280, "height": 720})
        page.goto(server.url)
        page.wait_for_function("document.getElementById('title').textContent === 'Live Cup'")
        # boards appear with real team names
        page.wait_for_selector(".card:not(.empty) .bar.white .name", timeout=60000)
        names = {n for _, _, n in TEAMS}
        assert page.locator(".card:not(.empty) .bar.white .name").first.inner_text() in names
        # pieces move: a move shows up as a last-move highlight / changed piece squares
        before = page.evaluate("() => [...document.querySelectorAll('.pc')].map(p => p.dataset.sq).join()")
        page.wait_for_function(
            "b => [...document.querySelectorAll('.pc')].map(p => p.dataset.sq).join() !== b",
            arg=before, timeout=60000)
        # a result banner shows
        page.wait_for_selector(".banner:not([hidden])", timeout=120000)
        # the tournament finishes; standings and bracket carry names (PROTOCOL v1.2)
        th.join(timeout=300)
        assert not th.is_alive() and t.champion()
        page.click("#tab-standings")
        page.wait_for_function("document.querySelectorAll('#standings-body tr').length === 4",
                               timeout=30000)
        text = page.locator("#standings-body").inner_text()
        assert all(n in text for n in names)
        page.click("#tab-bracket")
        page.wait_for_selector(".match", timeout=30000)
        assert any(n in page.locator("#bracket").inner_text() for n in names)
        browser.close()
