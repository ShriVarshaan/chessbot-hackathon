"""Playwright checks for the live display, run against tests/frontend/mock_feed.py."""
import json
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.slow

sync_api = pytest.importorskip("playwright.sync_api")

ROOT = Path(__file__).resolve().parents[2]
MOCK = Path(__file__).with_name("mock_feed.py")
SHOTS = ROOT / "test-results"
START = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
HOSTILE = "<img src=x onerror=alert(1)>"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_mock(port, *args):
    p = subprocess.Popen([sys.executable, str(MOCK), "--port", str(port), *args],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    p.stdout.readline()          # "mock feed on ..." once the socket is listening
    wait_ready(port, p)
    return p


def wait_ready(port, p, timeout=30.0):
    """Readiness probe: /api/state answers (a loaded machine can be slow to serve)."""
    import http.client
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if p.poll() is not None:
            raise RuntimeError("mock feed exited early: %s" % p.stdout.read())
        try:
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
            c.request("GET", "/api/state")
            ok = c.getresponse().status == 200
            c.close()
            if ok:
                return
        except OSError:
            pass
        time.sleep(0.1)
    raise RuntimeError("mock feed on port %d not ready after %.0f s" % (port, timeout))


def stop(p):
    p.kill()
    p.wait(timeout=10)


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as pw:
        try:
            b = pw.chromium.launch(headless=True)
        except Exception as e:  # chromium not installed
            pytest.skip("chromium unavailable: %s" % e)
        yield b
        b.close()


@pytest.fixture
def page(browser):
    ctx = browser.new_context(viewport={"width": 1280, "height": 720})
    pg = ctx.new_page()
    pg.dialogs = []
    pg.on("dialog", lambda d: (pg.dialogs.append(d.message), d.dismiss()))
    yield pg
    ctx.close()


def settle(page):
    """Wait until every piece transition has finished and captured pieces are gone."""
    page.wait_for_function("document.getAnimations().length === 0 && !document.querySelector('.pc.cap')",
                           timeout=30000)


def script_server(tmp_path, events, parallel=1, speed="1", title="Chess Bot Arena"):
    f = tmp_path / "scenario.json"
    f.write_text(json.dumps({"parallel": parallel, "title": title, "events": events}), encoding="utf-8")
    port = free_port()
    return start_mock(port, "--script", str(f), "--speed", speed), "http://127.0.0.1:%d/" % port


def gs(gid, fen=START, white=("t01", "White Bot"), black=("t03", "Black Bot"), slot=0, moves=(), delay=0.0):
    return {"delay": delay, "event": "game_start", "data": {
        "slot": slot, "game_id": gid, "stage": "swiss", "round": 2,
        "white": {"id": white[0], "name": white[1]}, "black": {"id": black[0], "name": black[1]},
        "fen": fen, "moves": list(moves), "clocks": {"white": 60, "black": 60}, "armageddon": False}}


def mv(uci, delay, gid="g1", slot=0):
    return {"delay": delay, "event": "move", "data": {"slot": slot, "game_id": gid, "uci": uci}}


def placement(page):
    """Piece placement string reconstructed from the DOM (data-sq / data-piece)."""
    pieces = page.evaluate("""() => [...document.querySelectorAll('.card[data-slot="0"] .pc:not(.cap)')]
        .map(e => [e.dataset.sq, e.dataset.piece])""")
    grid = {sq: code for sq, code in pieces}
    rows = []
    for rank in range(8, 0, -1):
        s, empty = "", 0
        for f in "abcdefgh":
            c = grid.get(f + str(rank))
            if not c:
                empty += 1
                continue
            s += str(empty) if empty else ""
            empty = 0
            s += c[1] if c[0] == "w" else c[1].lower()
        rows.append(s + (str(empty) if empty else ""))
    return "/".join(rows)


# 1 ------------------------------------------------------------------------
@pytest.mark.parametrize("n", [1, 2, 4, 8])
def test_card_count_and_no_scrollbars(page, n):
    port = free_port()
    p = start_mock(port, "--parallel", str(n), "--speed", "3", "--seed", "4")
    try:
        page.goto("http://127.0.0.1:%d/" % port)
        page.wait_for_function("document.querySelectorAll('.card').length === %d" % n)
        assert page.locator(".card:visible").count() == n
        page.wait_for_selector(".card:not(.empty)", timeout=20000)
        m = page.evaluate("""() => ({sh: document.documentElement.scrollHeight, ih: innerHeight,
            sw: document.documentElement.scrollWidth, iw: innerWidth,
            inside: [...document.querySelectorAll('.card')].every(c => {
              const r = c.getBoundingClientRect(), b = c.querySelector('.boardwrap').getBoundingClientRect();
              return b.top >= r.top - 1 && b.bottom <= r.bottom + 1 && b.left >= r.left - 1 && b.right <= r.right + 1 && b.width > 100;})})""")
        assert m["sh"] <= m["ih"] and m["sw"] <= m["iw"], m
        assert m["inside"], m
        SHOTS.mkdir(exist_ok=True)
        page.wait_for_function("document.querySelectorAll('.card:not(.empty)').length >= %d" % min(n, 4), timeout=15000)
        bsize = "Math.min(...[...document.querySelectorAll('.boardwrap')].map(b => b.getBoundingClientRect().width))"
        if n in (4, 8):
            page.screenshot(path=str(SHOTS / ("display-%d-boards-1280x720.png" % n)))
            if n == 8:
                assert page.evaluate(bsize) >= 220
        page.set_viewport_size({"width": 1920, "height": 1080})
        page.wait_for_function("document.querySelector('.boardwrap').getBoundingClientRect().width > 300")
        page.screenshot(path=str(SHOTS / ("display-%d-boards-1920x1080.png" % n)))
        if n == 4:
            assert page.evaluate(bsize) >= 440
            assert page.evaluate("document.documentElement.scrollHeight <= innerHeight")
    finally:
        stop(p)


# 2 ------------------------------------------------------------------------
def test_move_animates_and_settles(page, tmp_path):
    p, url = script_server(tmp_path, [gs("g1"), {"delay": 0.1, "event": "turn", "data": {
        "slot": 0, "game_id": "g1", "color": "white", "clocks": {"white": 60, "black": 60}}}, mv("e2e4", 1.5)])
    try:
        page.goto(url)
        page.wait_for_selector('.pc[data-sq="e2"]')
        samples = page.evaluate("""() => new Promise(res => {
            const t = () => getComputedStyle(document.querySelector('.pc[data-sq="e4"]')).transform;
            const iv = setInterval(() => {
              if (!document.querySelector('.pc[data-sq="e4"]')) return;
              clearInterval(iv);
              const a = t();
              setTimeout(() => { const b = t(); setTimeout(() => res([a, b, t()]), 400); }, 100);
            }, 5);
        })""")
        a, b, final = samples
        assert a != b, samples          # still moving 100 ms in
        assert b != final, samples      # and had not arrived yet
        assert placement(page) == "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR"
        assert page.locator(".card .bar.black.tomove").count() == 1   # black to move after e4
    finally:
        stop(p)


# 3 ------------------------------------------------------------------------
def test_castling(page, tmp_path):
    p, url = script_server(tmp_path, [gs("g1", "r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1"), mv("e1g1", 0.8), mv("e8c8", 0.5)])
    try:
        page.goto(url)
        page.wait_for_selector('.pc[data-sq="c8"]', timeout=8000)
        settle(page)
        assert placement(page) == "2kr3r/8/8/8/8/8/8/R4RK1"
    finally:
        stop(p)


def test_en_passant_and_promotion(page, tmp_path):
    ep = "4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 1"
    p, url = script_server(tmp_path, [gs("g1", ep), mv("e5d6", 0.8)])
    try:
        page.goto(url)
        page.wait_for_selector('.pc[data-sq="d6"]', timeout=30000)
        settle(page)
        assert placement(page) == "4k3/8/3P4/8/8/8/8/4K3"
    finally:
        stop(p)
    p, url = script_server(tmp_path, [gs("g1", "4k3/P7/8/8/8/8/8/4K3 w - - 0 1"), mv("a7a8q", 0.8)])
    try:
        page.goto(url)
        page.wait_for_selector('.pc[data-sq="a8"][data-piece="wQ"]', timeout=30000)
        settle(page)
        assert placement(page) == "Q3k3/8/8/8/8/8/8/4K3"
        assert page.locator('.pc[data-sq="a8"]').get_attribute("src").endswith("wQ.svg")
    finally:
        stop(p)
    # under-promotion with capture: a7xb8=N
    p, url = script_server(tmp_path, [gs("g1", "1r2k3/P7/8/8/8/8/8/4K3 w - - 0 1"), mv("a7b8n", 0.8)])
    try:
        page.goto(url)
        page.wait_for_selector('.pc[data-sq="b8"][data-piece="wN"]', timeout=30000)
        settle(page)
        assert placement(page) == "1N2k3/8/8/8/8/8/8/4K3"
        assert page.locator('.pc[data-sq="b8"]').get_attribute("src").endswith("wN.svg")
        assert page.locator(".pc").count() == 3
    finally:
        stop(p)


# 4 ------------------------------------------------------------------------
def test_result_banner_holds_then_next_game(page, tmp_path):
    ev = [gs("g1", white=("t01", "Alpha"), black=("t03", "Bravo")), mv("e2e4", 0.3),
          {"delay": 0.3, "event": "game_end", "data": {"slot": 0, "game_id": "g1", "result": "1/2-1/2",
                                                       "termination": "threefold_repetition", "detail": ""}},
          gs("g2", white=("t05", "Charlie"), black=("t06", "Delta"), delay=0.5)]
    p, url = script_server(tmp_path, ev)
    try:
        page.add_init_script("""
          window.__t = {};
          new MutationObserver(() => {
            const b = document.querySelector('.banner');
            if (b && !b.hidden && !window.__t.shown) window.__t.shown = performance.now();
            const n = document.querySelector('.bar.white .name');
            if (n && n.textContent === 'Charlie' && !window.__t.next) window.__t.next = performance.now();
          }).observe(document, {subtree: true, attributes: true, childList: true, characterData: true});
        """)
        page.goto(url)
        page.wait_for_selector(".banner:not([hidden])", timeout=8000)
        assert "½–½" in page.inner_text(".banner-result")
        assert "threefold repetition" in page.inner_text(".banner-result")
        page.wait_for_function("performance.now() - window.__t.shown > 3000")
        assert page.locator(".banner:not([hidden])").count() == 1
        assert page.inner_text(".bar.white .name") == "Alpha"
        page.wait_for_function("document.querySelector('.bar.white .name').textContent === 'Charlie'", timeout=5000)
        t = page.evaluate("window.__t")
        assert t["next"] - t["shown"] >= 3990, t
        assert page.locator(".banner:not([hidden])").count() == 0
        assert page.inner_text(".bar.black .name") == "Delta"
    finally:
        stop(p)


# 5-7 ----------------------------------------------------------------------
@pytest.fixture
def content(tmp_path):
    rows = [{"rank": 1, "team_id": "t01", "name": "Unseen Alpha", "score": 3.5, "buchholz": 6.0, "head_to_head": None,
             "sonneborn_berger": 5.25, "wins": 3, "draw_order": 1},
            {"rank": 2, "team_id": "t02", "name": HOSTILE, "score": 3.0, "buchholz": 7.5, "head_to_head": 1.0,
             "sonneborn_berger": 4.5, "wins": 2, "draw_order": 2}]
    matches = [{"match_id": "QF1", "stage": "qf", "high_seed": "t01", "high_name": "Unseen Alpha", "low_seed": None, "low_name": None, "score": [0, 0], "winner": "t01"},
               {"match_id": "QF2", "stage": "qf", "high_seed": "t02", "high_name": HOSTILE, "low_seed": "t03", "low_name": "Quiet Bot", "score": [1, 2], "winner": "t03"},
               {"match_id": "SF1", "stage": "sf", "high_seed": "t01", "high_name": "Unseen Alpha", "low_seed": "t03", "low_name": "Quiet Bot", "score": [0, 0], "winner": None},
               {"match_id": "SF2", "stage": "sf", "high_seed": None, "high_name": None, "low_seed": None, "low_name": None, "score": [0, 0], "winner": None},
               {"match_id": "F", "stage": "final", "high_seed": None, "high_name": None, "low_seed": None, "low_name": None, "score": [0, 0], "winner": None}]
    ev = [gs("g1", white=("t02", HOSTILE), black=("t03", "Quiet Bot")),
          {"delay": 0.2, "event": "standings", "data": {"rows": rows}},
          {"delay": 0.1, "event": "bracket", "data": {"matches": matches}},
          {"delay": 0.1, "event": "status", "data": {"phase": "knockout", "round": 1, "paused": True, "message": "Lunch break"}}]
    p, url = script_server(tmp_path, ev, title="Hackathon Cup 2026")
    yield url
    stop(p)


def test_title_from_snapshot(page, content):
    page.goto(content)
    page.wait_for_function("document.getElementById('title').textContent === 'Hackathon Cup 2026'")
    assert page.title() == "Hackathon Cup 2026"
    page.goto(content + "?title=Override")
    page.wait_for_selector(".bar.white .name")
    assert page.inner_text("#title") == "Override"


def test_pause_freezes_clocks(page, tmp_path):
    ev = [gs("g1"), {"delay": 0.1, "event": "turn", "data": {"slot": 0, "game_id": "g1", "color": "white",
                                                            "clocks": {"white": 50, "black": 50}}},
          {"delay": 1.5, "event": "status", "data": {"phase": "swiss", "round": 1, "paused": True, "message": "Break"}}]
    p, url = script_server(tmp_path, ev)
    try:
        page.goto(url)
        page.wait_for_function("document.getElementById('status-pill').textContent === 'Paused'")
        a = page.inner_text(".bar.white .clock")
        assert a != "0:50"                     # it was ticking before the pause
        page.wait_for_timeout(1300)            # real time must pass to prove it stays frozen
        assert page.inner_text(".bar.white .clock") == a
    finally:
        stop(p)


def test_black_above_white(page, content):
    page.goto(content)
    page.wait_for_selector(".bar.white .name")
    bk = page.locator(".bar.black").bounding_box()
    wh = page.locator(".bar.white").bounding_box()
    bd = page.locator(".boardwrap").bounding_box()
    assert bk["y"] + bk["height"] <= bd["y"] + 1
    assert wh["y"] >= bd["y"] + bd["height"] - 1
    assert page.inner_text(".bar.black .name") == "Quiet Bot"
    page.wait_for_function("document.getElementById('status-msg').textContent === 'Lunch break'")
    assert page.inner_text("#status-pill") == "Paused"


def test_standings_and_bracket_tabs(page, content):
    page.goto(content)
    page.wait_for_function("document.querySelectorAll('#standings-body tr').length === 2")
    page.keyboard.press("2")
    assert page.locator("#view-standings").is_visible()
    cells = [c.strip() for c in page.locator("#standings-body tr").nth(0).locator("td").all_inner_texts()]
    assert cells == ["1", "Unseen Alpha", "3.5", "6", "", "5.25", "3"]   # never in a game_start
    row2 = [c.strip() for c in page.locator("#standings-body tr").nth(1).locator("td").all_inner_texts()]
    assert row2 == ["2", HOSTILE, "3", "7.5", "1", "4.5", "2"]
    page.keyboard.press("3")
    assert page.locator("#view-bracket").is_visible()
    page.wait_for_function("document.querySelectorAll('.match').length === 5")
    qf1 = page.locator('.match[data-match="QF1"]').inner_text()
    assert "bye" in qf1 and "Unseen Alpha" in qf1
    assert page.locator('.match[data-match="SF1"]').inner_text().count("Unseen Alpha") == 1
    assert page.locator('.match[data-match="QF2"] .side.win').inner_text().split("\n")[0] == "Quiet Bot"
    assert "TBD" in page.locator('.match[data-match="SF2"]').inner_text()
    page.keyboard.press("1")
    assert page.locator("#view-boards").is_visible()


def test_hostile_name_is_text(page, content):
    page.goto(content)
    page.wait_for_selector(".bar.white .name")
    assert page.inner_text(".bar.white .name") == HOSTILE
    page.wait_for_function("document.querySelectorAll('#standings-body tr').length === 2")
    assert page.locator("img[src='x']").count() == 0
    assert page.locator(".bar img").count() == 0
    assert page.dialogs == []
    page.keyboard.press("2")
    assert page.locator("#standings-body td.team").nth(1).inner_text() == HOSTILE
    assert page.locator("#standings-body img").count() == 0


# 8 ------------------------------------------------------------------------
def test_reconnect_badge_and_recovery(page):
    port = free_port()
    p = start_mock(port, "--parallel", "2", "--speed", "3", "--seed", "1")
    try:
        page.goto("http://127.0.0.1:%d/" % port)
        page.wait_for_selector(".card:not(.empty)", timeout=45000)
        assert not page.locator("#conn").is_visible()
    finally:
        stop(p)
    page.wait_for_selector("#conn", state="visible", timeout=30000)
    assert "reconnecting" in page.inner_text("#conn")
    p = start_mock(port, "--parallel", "3", "--speed", "3", "--seed", "2")
    try:
        page.wait_for_selector("#conn", state="hidden", timeout=45000)
        page.wait_for_function("document.querySelectorAll('.card').length === 3", timeout=30000)   # rebuilt from snapshot
        page.wait_for_selector(".card:not(.empty)", timeout=45000)
    finally:
        stop(p)
