/* Live display: SSE client, per-slot queues, clocks, standings, bracket. */
(function () {
  "use strict";
  var HOLD_MS = 4000;
  var reduced = window.matchMedia("(prefers-reduced-motion: reduce)");

  var q = new URLSearchParams(location.search);
  var state = { n: 0, views: [], names: {}, standings: [], bracket: null, status: null, view: "boards" };
  var $ = function (id) { return document.getElementById(id); };
  var grid = $("grid");

  /* ---------- helpers ---------- */
  var STAGE = { swiss: "Swiss", qf: "Quarterfinal", sf: "Semifinal", "final": "Final" };
  var TERM = {
    checkmate: "checkmate", stalemate: "stalemate", insufficient_material: "insufficient material",
    threefold_repetition: "threefold repetition", fifty_moves: "fifty-move rule", ply_cap: "move limit reached",
    time_forfeit: "time forfeit", illegal_move: "illegal move", invalid_output: "invalid output",
    bad_return: "bad return value", exception: "bot error", crash: "bot crashed",
    startup_failure: "failed to start", forfeit: "forfeit", aborted: "game aborted"
  };
  var RESULT = { "1-0": "1–0", "0-1": "0–1", "1/2-1/2": "½–½" };

  function nameOf(id) { return (id != null && state.names[id]) || (id == null ? "" : String(id)); }
  function remember(p) { if (p && p.id != null && p.name != null) state.names[p.id] = p.name; }
  function num(n) { return n == null ? "" : String(+Number(n).toFixed(2)); }

  function fmtClock(s) {
    if (s < 0 || !isFinite(s)) s = 0;
    if (s < 10) return (Math.floor(s * 10) / 10).toFixed(1);
    var t = Math.floor(s), m = Math.floor(t / 60), r = t % 60;
    return m + ":" + (r < 10 ? "0" : "") + r;
  }

  /* ---------- cards ---------- */
  function gridDims(n) {
    if (n <= 1) return [1, 1];
    if (n === 2) return [2, 1];
    if (n <= 4) return [2, 2];
    if (n <= 6) return [3, 2];
    return [4, 2];
  }

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  function makeView(i) {
    var card = el("div", "card empty");
    card.dataset.slot = i;
    var inner = el("div", "inner");
    var col = el("div", "col");
    var bar = {}, m1, m2;
    ["black", "white"].forEach(function (c) {
      var b = el("div", "bar " + c);
      b.dataset.color = c;
      var dot = el("span", "dot");
      var nm = el("span", "name");
      var ck = el("span", "clock", "");
      b.appendChild(dot); b.appendChild(nm);
      if (c === "black") {
        var meta = el("span", "meta");
        m1 = el("span", "meta-stage"); m2 = el("span", "meta-id");
        meta.appendChild(m1); meta.appendChild(m2);
        b.appendChild(meta);
      }
      b.appendChild(ck);
      bar[c] = { root: b, name: nm, clock: ck };
    });
    var wrap = el("div", "boardwrap");
    var bd = el("div");
    var banner = el("div", "banner");
    banner.hidden = true;
    var b1 = el("div", "banner-result"), b2 = el("div", "banner-detail");
    banner.appendChild(b1); banner.appendChild(b2);
    var wait = el("div", "waiting", "Waiting for next game");
    wrap.appendChild(bd); wrap.appendChild(banner); wrap.appendChild(wait);
    col.appendChild(bar.black.root); col.appendChild(wrap); col.appendChild(bar.white.root);
    inner.appendChild(col);
    card.appendChild(inner);
    var v = {
      i: i, card: card, bar: bar, banner: banner, b1: b1, b2: b2, m1: m1, m2: m2,
      board: new window.ChessBoard(bd), q: [], busy: false, game: null,
      clocks: { white: 0, black: 0 }, tick: null, t0: 0, shown: { white: "", black: "" }
    };
    return v;
  }

  function setLayout(n) {
    n = Math.max(0, Math.min(8, n | 0));
    var dims = gridDims(n);
    grid.style.setProperty("--cols", dims[0]);
    grid.style.setProperty("--rows", dims[1]);
    grid.dataset.n = n;
    while (state.views.length > n) { var v = state.views.pop(); v.card.remove(); }
    for (var i = state.views.length; i < n; i++) {
      var nv = makeView(i);
      state.views.push(nv);
      grid.appendChild(nv.card);
    }
    state.n = n;
  }

  function resetView(v) {
    v.q = []; v.busy = false; v.game = null; v.tick = null;
    v.card.classList.add("empty");
    v.card.classList.remove("ended");
    v.banner.hidden = true;
    v.board.clear();
    v.bar.black.name.textContent = ""; v.bar.white.name.textContent = "";
    v.bar.black.clock.textContent = ""; v.bar.white.clock.textContent = "";
    v.m1.textContent = ""; v.m2.textContent = "";
    markTurn(v, null);
  }

  function markTurn(v, color) {
    v.bar.white.root.classList.toggle("tomove", color === "white");
    v.bar.black.root.classList.toggle("tomove", color === "black");
  }

  function setClocks(v, c) {
    if (!c) return;
    v.clocks.white = +c.white; v.clocks.black = +c.black;
    v.t0 = performance.now();
    renderClocks(v, v.t0);
  }

  function renderClocks(v, now) {
    ["white", "black"].forEach(function (c) {
      var left = v.clocks[c];
      if (v.tick === c) left -= (now - v.t0) / 1000;
      var txt = fmtClock(left);
      var b = v.bar[c];
      if (v.game && v.shown[c] !== txt) { b.clock.textContent = txt; v.shown[c] = txt; }
      var flag = !!v.game && left <= 0 && (v.tick === c || v.clocks[c] <= 0);
      b.clock.classList.toggle("flag", flag);
      b.clock.classList.toggle("low", !flag && left < 5);
    });
  }

  /* ---------- clock loop (the only per-frame JS) ---------- */
  var loopHandle = null;
  function anyTicking() { return state.views.some(function (v) { return v.tick; }); }
  function stopLoop() { if (loopHandle != null) { clearTimeout(loopHandle); loopHandle = null; } }
  function loop() {
    loopHandle = null;
    if (state.view !== "boards") return;            // no DOM work while hidden; showView restarts
    var now = performance.now();
    state.views.forEach(function (v) { if (v.tick) renderClocks(v, now); });
    if (anyTicking()) loopHandle = setTimeout(loop, 100);
  }
  function ensureLoop() { if (loopHandle == null && state.view === "boards" && anyTicking()) loop(); }

  function freezeClocks() {
    var now = performance.now();
    state.views.forEach(function (v) {
      if (!v.tick) return;
      v.clocks[v.tick] = Math.max(0, v.clocks[v.tick] - (now - v.t0) / 1000);
      v.tick = null;
      renderClocks(v, now);
    });
    stopLoop();
  }

  /* ---------- game loading ---------- */
  function loadGame(v, d, instantMoves, turnColor) {
    remember(d.white); remember(d.black);
    v.game = { id: d.game_id, stage: d.stage, round: d.round, white: d.white, black: d.black, armageddon: !!d.armageddon };
    v.card.classList.remove("empty", "ended");
    v.banner.hidden = true;
    v.tick = null;
    v.shown = { white: "", black: "" };
    v.bar.white.name.textContent = d.white.name;
    v.bar.black.name.textContent = d.black.name;
    v.m1.textContent = (STAGE[d.stage] || d.stage) + (d.round != null ? ", round " + d.round : "");
    v.m2.textContent = d.game_id + (d.armageddon ? " (armageddon)" : "");
    v.board.setFen(d.fen);
    var moves = d.moves || [];
    for (var k = 0; k < moves.length; k++) v.board.move(moves[k], null, 0);
    if (moves.length) {
      var u = moves[moves.length - 1];
      v.board.setLast([idxOf(u.slice(0, 2)), idxOf(u.slice(2, 4))]);
    }
    setClocks(v, d.clocks);
    markTurn(v, v.board.turn === "w" ? "white" : "black");
    if (turnColor) { v.tick = turnColor; v.t0 = performance.now(); }
    renderClocks(v, performance.now());
    ensureLoop();
  }
  function idxOf(s) { return (8 - parseInt(s[1], 10)) * 8 + "abcdefgh".indexOf(s[0]); }

  function showEnd(v, d) {
    v.tick = null;
    var term = TERM[d.termination] || String(d.termination || "").replace(/_/g, " ");
    v.b1.textContent = (RESULT[d.result] || d.result) + " · " + term;
    var g = v.game, who = "";
    if (g && d.result === "1-0") who = g.white.name + " wins";
    else if (g && d.result === "0-1") who = g.black.name + " wins";
    else who = "Draw";
    v.b2.textContent = who + (d.detail ? " (" + d.detail + ")" : "");
    v.banner.hidden = false;
    v.card.classList.add("ended");
    renderClocks(v, performance.now());
  }

  /* ---------- per-slot queue ---------- */
  function enqueue(i, item) {
    var v = state.views[i];
    if (!v) return;
    v.q.push(item);
    pump(v);
  }
  function pump(v) {
    if (v.busy) return;
    while (v.q.length) {
      var wait = run(v, v.q.shift());
      if (wait > 0) {
        v.busy = true;
        setTimeout(function () { v.busy = false; pump(v); }, wait);
        return;
      }
    }
  }
  function moveDuration(backlog) {
    if (reduced.matches || document.hidden) return 0;
    if (backlog <= 3) return 200;
    return Math.max(60, 200 - (backlog - 3) * 35);
  }
  function run(v, it) {
    var d = it.d;
    switch (it.t) {
      case "start": loadGame(v, d, true, null); return 0;
      case "turn":
        if (!v.game || d.game_id !== v.game.id) return 0;
        setClocks(v, d.clocks);
        v.tick = d.color; v.t0 = performance.now();
        markTurn(v, d.color);
        renderClocks(v, v.t0);
        ensureLoop();
        return 0;
      case "move":
        if (!v.game || d.game_id !== v.game.id) return 0;
        var backlog = v.q.filter(function (x) { return x.t === "move"; }).length;
        var dur = moveDuration(backlog);
        v.board.move(d.uci, d.fen, dur);
        v.tick = null;
        setClocks(v, d.clocks);
        markTurn(v, v.board.turn === "w" ? "white" : "black");
        return dur > 0 ? dur + 20 : 0;
      case "end":
        if (!v.game || d.game_id !== v.game.id) return 0;
        showEnd(v, d);
        return HOLD_MS;
    }
    return 0;
  }

  /* ---------- snapshot ---------- */
  function setTitle(t) { $("title").textContent = t; document.title = t; }
  function applySnapshot(s) {
    if (s.title && !q.get("title")) setTitle(s.title);
    state.views.forEach(function (v) { v.card.remove(); });
    state.views = [];
    state.names = state.names || {};
    var slots = s.slots || [];
    slots.forEach(function (sl) { if (sl) { remember(sl.white); remember(sl.black); } });
    setLayout(s.layout && s.layout.parallel != null ? s.layout.parallel : slots.length);
    slots.forEach(function (sl, i) {
      var v = state.views[i];
      if (!v || !sl) return;
      loadGame(v, sl, true, sl.result ? null : (sl.turn || null));
      if (sl.result) showEnd(v, { result: sl.result, termination: sl.termination, detail: sl.detail, game_id: sl.game_id });
    });
    if (s.standings) applyStandings(s.standings);
    applyBracket(s.bracket || null);
    if (s.status) applyStatus(s.status);
  }

  /* ---------- header ---------- */
  function applyStatus(s) {
    state.status = s;
    var phase = { swiss: "Swiss", knockout: "Knockout", done: "Finished", idle: "Idle" }[s.phase] || s.phase || "";
    $("phase").textContent = phase + (s.round ? ", round " + s.round : "");
    var pill = $("status-pill");
    pill.textContent = s.paused ? "Paused" : (s.phase === "idle" || s.phase === "done" ? phase : "Running");
    pill.classList.toggle("paused", !!s.paused);
    $("status-msg").textContent = s.message || "";
    document.body.classList.toggle("is-paused", !!s.paused);
    if (s.paused) freezeClocks();
  }

  /* ---------- standings ---------- */
  function applyStandings(rows) {
    state.standings = rows;
    var body = $("standings-body");
    body.textContent = "";
    $("standings-empty").hidden = rows.length > 0;
    $("standings-table").hidden = rows.length === 0;
    rows.forEach(function (r) {
      var tr = document.createElement("tr");
      var cells = [
        [r.rank, "num rank"],
        [r.name != null ? r.name : nameOf(r.team_id), "team"],
        [num(r.score), "num score"], [num(r.buchholz), "num"],
        [num(r.head_to_head), "num"], [num(r.sonneborn_berger), "num"], [r.wins, "num"]
      ];
      cells.forEach(function (c) { tr.appendChild(el("td", c[1], c[0] == null ? "" : String(c[0]))); });
      body.appendChild(tr);
    });
  }

  /* ---------- bracket ---------- */
  function applyBracket(b) {
    state.bracket = b;
    var root = $("bracket");
    root.textContent = "";
    $("bracket-empty").hidden = !!(b && b.matches && b.matches.length);
    if (!b || !b.matches) return;
    [["qf", "Quarterfinals"], ["sf", "Semifinals"], ["final", "Final"]].forEach(function (st) {
      var col = el("div", "bcol");
      col.appendChild(el("h2", "bhead", st[1]));
      var list = el("div", "blist");
      b.matches.filter(function (m) { return m.stage === st[0]; }).forEach(function (m) {
        var box = el("div", "match");
        box.dataset.match = m.match_id;
        var sc = m.score || [null, null];
        [[m.high_seed, sc[0], m.high_name], [m.low_seed, sc[1], m.low_name]].forEach(function (pair) {
          var row = el("div", "side");
          var id = pair[0];
          var label = id == null ? (st[0] === "qf" ? "bye" : "TBD") : (pair[2] != null ? pair[2] : nameOf(id));
          var nm = el("span", "sname" + (id == null ? " empty" : ""), label);
          var s = el("span", "sscore", pair[1] == null ? "" : String(pair[1]));
          if (id != null && m.winner === id) row.classList.add("win");
          row.appendChild(nm); row.appendChild(s);
          box.appendChild(row);
        });
        list.appendChild(box);
      });
      col.appendChild(list);
      root.appendChild(col);
    });
  }

  /* ---------- tabs ---------- */
  function showView(name) {
    state.view = name;
    ["boards", "standings", "bracket"].forEach(function (n) {
      $("view-" + n).hidden = n !== name;
      $("tab-" + n).setAttribute("aria-selected", n === name ? "true" : "false");
    });
    if (name === "boards") {
      var now = performance.now();
      state.views.forEach(function (v) { renderClocks(v, now); });
      ensureLoop();
    }
  }
  $("tabs").addEventListener("click", function (e) {
    var b = e.target.closest("button[data-view]");
    if (b) showView(b.dataset.view);
  });
  document.addEventListener("keydown", function (e) {
    if (e.ctrlKey || e.altKey || e.metaKey) return;
    var m = { "1": "boards", "2": "standings", "3": "bracket" }[e.key];
    if (m) showView(m);
  });

  /* ---------- SSE ---------- */
  var handlers = {
    snapshot: applySnapshot,
    layout: function (d) { setLayout(d.parallel); },
    game_start: function (d) { remember(d.white); remember(d.black); enqueue(d.slot, { t: "start", d: d }); },
    turn: function (d) { enqueue(d.slot, { t: "turn", d: d }); },
    move: function (d) { enqueue(d.slot, { t: "move", d: d }); },
    game_end: function (d) { enqueue(d.slot, { t: "end", d: d }); },
    standings: function (d) { applyStandings(d.rows || []); },
    bracket: function (d) { applyBracket(d); },
    status: applyStatus
  };
  var es = null, retry = null;
  function connect() {
    if (es) es.close();
    es = new EventSource("/events");
    es.onopen = function () { $("conn").hidden = true; };
    es.onerror = function () {
      $("conn").hidden = false;
      if (es.readyState === 2 && retry == null) {
        retry = setTimeout(function () { retry = null; connect(); }, 1500);
      }
    };
    Object.keys(handlers).forEach(function (type) {
      es.addEventListener(type, function (ev) {
        var d;
        try { d = JSON.parse(ev.data); } catch (e) { return; }
        try { handlers[type](d); } catch (err) { if (window.console) console.error(type, err); }
        // standings/bracket refresh may need names learned later
        if (type === "game_start") { applyStandings(state.standings); applyBracket(state.bracket); }
      });
    });
  }

  if (q.get("title")) setTitle(q.get("title"));
  setLayout(0);
  applyStandings([]);
  applyBracket(null);
  connect();
  window.__arena = state;   // read-only debugging handle
})();
