/* Board: 64-square CSS grid + persistent, absolutely positioned piece <img>s.
 * Holds a tiny placement-only position model and applies UCI moves to it. */
(function () {
  "use strict";
  var FILES = "abcdefgh";
  var CODES = ["wK", "wQ", "wR", "wB", "wN", "wP", "bK", "bQ", "bR", "bB", "bN", "bP"];
  var START_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1";

  function idx(sq) { return (8 - parseInt(sq[1], 10)) * 8 + FILES.indexOf(sq[0]); }
  function name(i) { return FILES[i % 8] + (8 - Math.floor(i / 8)); }

  function preload() {
    CODES.forEach(function (c) { var im = new Image(); im.src = "pieces/" + c + ".svg"; });
  }

  function Board(el) {
    this.el = el;
    this.el.classList.add("board");
    this.sq = [];
    for (var i = 0; i < 64; i++) {
      var s = document.createElement("div");
      s.className = "sq " + (((i % 8) + Math.floor(i / 8)) % 2 === 0 ? "light" : "dark");
      this.el.appendChild(s);
      this.sq.push(s);
    }
    this.layer = document.createElement("div");
    this.layer.className = "pieces";
    this.el.appendChild(this.layer);
    this.cells = new Array(64).fill(null);
    this.turn = "w";
    this.last = [];
    this.resyncs = 0;
  }

  Board.prototype._place = function (p, i) {
    var col = i % 8, row = Math.floor(i / 8);
    p.el.style.transform = "translate(" + col * 100 + "%," + row * 100 + "%)";
    p.el.dataset.sq = name(i);
    this.cells[i] = p;
  };

  Board.prototype._make = function (code, i) {
    var im = document.createElement("img");
    im.className = "pc";
    im.src = "pieces/" + code + ".svg";
    im.alt = "";
    im.draggable = false;
    im.dataset.piece = code;
    this.layer.appendChild(im);
    var p = { code: code, el: im };
    this._place(p, i);
    return p;
  };

  Board.prototype.clear = function () {
    while (this.layer.firstChild) this.layer.removeChild(this.layer.firstChild);
    this.cells.fill(null);
    this.setLast([]);
  };

  Board.prototype.setFen = function (fen) {
    this.clear();
    var parts = (fen || START_FEN).split(" ");
    var rows = parts[0].split("/");
    for (var r = 0; r < 8 && r < rows.length; r++) {
      var c = 0;
      for (var k = 0; k < rows[r].length; k++) {
        var ch = rows[r][k];
        if (/\d/.test(ch)) { c += parseInt(ch, 10); continue; }
        var code = (ch === ch.toUpperCase() ? "w" : "b") + ch.toUpperCase();
        if (c < 8) this._make(code, r * 8 + c);
        c++;
      }
    }
    this.turn = parts[1] === "b" ? "b" : "w";
  };

  Board.prototype.placement = function () {
    var out = [];
    for (var r = 0; r < 8; r++) {
      var s = "", empty = 0;
      for (var c = 0; c < 8; c++) {
        var p = this.cells[r * 8 + c];
        if (!p) { empty++; continue; }
        if (empty) { s += empty; empty = 0; }
        s += p.code[0] === "w" ? p.code[1] : p.code[1].toLowerCase();
      }
      if (empty) s += empty;
      out.push(s);
    }
    return out.join("/");
  };

  Board.prototype.setLast = function (squares) {
    this.last.forEach(function (i) { this.sq[i].classList.remove("last"); }, this);
    this.last = squares;
    squares.forEach(function (i) { this.sq[i].classList.add("last"); }, this);
  };

  /* Apply one UCI move. dur = transition ms (0 = instant). fen (optional) is
   * the authoritative position after the move; on mismatch we re-sync. */
  Board.prototype.move = function (uci, fen, dur) {
    dur = dur || 0;
    this.el.style.setProperty("--dur", dur + "ms");
    var from = idx(uci.slice(0, 2)), to = idx(uci.slice(2, 4)), promo = uci[4];
    var p = this.cells[from];
    if (!p) {
      if (fen) { this.resyncs++; this.setFen(fen); }
      return false;
    }
    var fromRow = Math.floor(from / 8), fromCol = from % 8, toCol = to % 8;
    var captured = this.cells[to];
    var kind = p.code[1];
    if (kind === "P" && !captured && fromCol !== toCol) {            // en passant
      var ep = fromRow * 8 + toCol;
      captured = this.cells[ep];
      this.cells[ep] = null;
    }
    if (captured) this._fade(captured, dur);
    this.cells[from] = null;
    if (kind === "K" && Math.abs(toCol - fromCol) === 2) {           // castling
      var rFrom = fromRow * 8 + (toCol > fromCol ? 7 : 0);
      var rTo = fromRow * 8 + (toCol > fromCol ? toCol - 1 : toCol + 1);
      var rook = this.cells[rFrom];
      if (rook) { this.cells[rFrom] = null; this._place(rook, rTo); }
    }
    this._place(p, to);
    if (promo) {
      p.code = p.code[0] + promo.toUpperCase();
      var el = p.el, code = p.code;
      var swap = function () { el.src = "pieces/" + code + ".svg"; el.dataset.piece = code; };
      if (dur > 0) setTimeout(swap, dur); else swap();
    }
    this.turn = this.turn === "w" ? "b" : "w";
    this.setLast([from, to]);
    if (fen && this.placement() !== fen.split(" ")[0]) {
      this.resyncs++;
      this.setFen(fen);
      this.setLast([from, to]);
    }
    return true;
  };

  Board.prototype._fade = function (p, dur) {
    var el = p.el;
    delete el.dataset.sq;
    if (dur <= 0) { el.remove(); return; }
    el.classList.add("cap");
    setTimeout(function () { el.remove(); }, dur + 60);
  };

  preload();
  window.ChessBoard = Board;
  window.ChessBoard.START_FEN = START_FEN;
})();
