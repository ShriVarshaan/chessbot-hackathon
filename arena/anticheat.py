"""Anti-cheat evidence (PLAN 2.11, T17): `python -m arena anticheat`. Never an automatic DQ.

1. Engine use. Each bot move (book plies and forced moves skipped) is compared with a UCI
   engine's analysis at a fixed depth: top-1 / top-3 match rate and average centipawn loss
   (ACPL) per team. A team is flagged when top1 >= 70 % and ACPL <= 20 over >= 40 moves.
   Moves come from <results>/games/*.json (exact bot moves), or from a PGN file (--pgn) where
   every move after --skip-plies counts.
2. Copied code. MOSS-style winnowing over normalised Python tokens (identifiers, numbers and
   strings collapsed, comments and layout dropped) compares every pair of teams and each team
   against a reference corpus (--refs DIR: one sub-folder or .py file per reference engine).
   Pairs at or above --threshold are reported, highest first. AI-written code can resemble
   well-known engines, so a high score is a prompt to read the code, not proof.
"""
from __future__ import annotations

import hashlib
import io
import json
import keyword
import re
import statistics
import tokenize
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

import chess

# ----------------------------------------------------------------------------- engine use

TOP1_FLAG = 0.70
ACPL_FLAG = 20.0
MIN_MOVES = 40
CPL_CAP = 1000
MATE = 10000

# analyse(board, move) -> (top_moves: list[uci] best first, cp_loss: float)
Analyser = Callable[[chess.Board, chess.Move], tuple[list[str], float]]


@dataclass
class EngineStats:
    team: str
    moves: int = 0
    top1: int = 0
    top3: int = 0
    cpl: list[float] = field(default_factory=list)

    @property
    def top1_rate(self) -> float:
        return self.top1 / self.moves if self.moves else 0.0

    @property
    def top3_rate(self) -> float:
        return self.top3 / self.moves if self.moves else 0.0

    @property
    def acpl(self) -> float:
        return sum(self.cpl) / len(self.cpl) if self.cpl else 0.0

    @property
    def flagged(self) -> bool:
        return (self.moves >= MIN_MOVES and self.top1_rate >= TOP1_FLAG
                and self.acpl <= ACPL_FLAG)

    def to_dict(self) -> dict:
        return {"team": self.team, "moves": self.moves, "top1": round(self.top1_rate, 3),
                "top3": round(self.top3_rate, 3), "acpl": round(self.acpl, 1),
                "flagged": self.flagged}


def stockfish_analyser(path: str, depth: int = 12) -> tuple[Analyser, Callable[[], None]]:
    """An Analyser backed by a UCI engine (organiser side only; bots may not use one)."""
    import chess.engine
    engine = chess.engine.SimpleEngine.popen_uci(path)
    limit = chess.engine.Limit(depth=depth)

    def analyse(board: chess.Board, move: chess.Move) -> tuple[list[str], float]:
        infos = engine.analyse(board, limit, multipv=3)
        top = [i["pv"][0].uci() for i in infos if i.get("pv")]
        best = infos[0]["score"].pov(board.turn).score(mate_score=MATE)
        if top and top[0] == move.uci():
            return top, 0.0
        played = engine.analyse(board, limit, root_moves=[move])
        score = played["score"].pov(board.turn).score(mate_score=MATE)
        return top, float(min(CPL_CAP, max(0, best - score)))

    return analyse, engine.quit


def game_moves_from_json(path: Path) -> Iterable[tuple[str, chess.Board, chess.Move]]:
    """(team, position before the move, move) for every bot move of one stored game."""
    g = json.loads(path.read_text(encoding="utf-8"))
    bot_plies = {r["ply"]: r["color"] for r in g.get("records", [])}
    board = chess.Board()
    for ply, uci in enumerate(g.get("moves", []), start=1):
        move = chess.Move.from_uci(uci)
        color = bot_plies.get(ply)
        if color:
            yield g[color], board.copy(stack=False), move
        board.push(move)


def game_moves_from_pgn(path: Path, skip_plies: int = 6):
    import chess.pgn
    with open(path, encoding="utf-8") as fh:
        while True:
            game = chess.pgn.read_game(fh)
            if game is None:
                return
            names = {chess.WHITE: game.headers.get("White", "?"),
                     chess.BLACK: game.headers.get("Black", "?")}
            board = game.board()
            for ply, move in enumerate(game.mainline_moves(), start=1):
                if ply > skip_plies:
                    yield names[board.turn], board.copy(stack=False), move
                board.push(move)


def engine_report(moves: Iterable[tuple[str, chess.Board, chess.Move]],
                  analyse: Analyser) -> dict[str, EngineStats]:
    stats: dict[str, EngineStats] = {}
    for team, board, move in moves:
        if board.legal_moves.count() <= 1:          # forced
            continue
        s = stats.setdefault(team, EngineStats(team))
        top, cpl = analyse(board, move)
        s.moves += 1
        s.top1 += bool(top) and top[0] == move.uci()
        s.top3 += move.uci() in top[:3]
        s.cpl.append(cpl)
    return stats


# ----------------------------------------------------------------------------- similarity

K = 15          # tokens per k-gram
WINDOW = 6      # winnowing window
SIM_FLAG = 0.5


def normalised_tokens(source: str) -> list[str]:
    out = []
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(source).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return source.split()
    for t in toks:
        if t.type in (tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT,
                      tokenize.DEDENT, tokenize.ENCODING, tokenize.ENDMARKER):
            continue
        if t.type == tokenize.NAME:
            out.append(t.string if keyword.iskeyword(t.string) else "V")
        elif t.type == tokenize.NUMBER:
            out.append("N")
        elif t.type == tokenize.STRING:
            out.append("S")
        else:
            out.append(t.string)
    # docstrings / bare strings are layout, not logic
    cleaned = []
    for i, tok in enumerate(out):
        if tok == "S" and (i == 0 or out[i - 1] in (":", ";")) and \
                (i + 1 == len(out) or out[i + 1] not in (".", "[", "(", "%", "+")):
            continue
        cleaned.append(tok)
    return cleaned


def fingerprints(source: str, k: int = K, window: int = WINDOW) -> set[int]:
    toks = normalised_tokens(source)
    if len(toks) < k:
        return {int.from_bytes(hashlib.blake2b(" ".join(toks).encode(), digest_size=8)
                               .digest(), "big")} if toks else set()
    hashes = [int.from_bytes(hashlib.blake2b(" ".join(toks[i:i + k]).encode(),
                                             digest_size=8).digest(), "big")
              for i in range(len(toks) - k + 1)]
    if len(hashes) <= window:
        return {min(hashes)}
    fp = set()
    for i in range(len(hashes) - window + 1):
        win = hashes[i:i + window]
        fp.add(min(win))
    return fp


def code_of(path: Path) -> str:
    """All .py source of a folder (sorted) or one file."""
    if path.is_file():
        return path.read_text(encoding="utf-8", errors="replace")
    parts = []
    for f in sorted(path.rglob("*.py")):
        if "__pycache__" in f.parts or f.is_symlink():
            continue
        parts.append(f.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(parts)


def similarity(fa: set[int], fb: set[int]) -> float:
    if not fa or not fb:
        return 0.0
    return len(fa & fb) / min(len(fa), len(fb))


TEMPLATE = Path(__file__).resolve().parents[1] / "starter_kit" / "bot.py"


def similarity_report(teams: dict[str, Path], refs: dict[str, Path] | None = None,
                      threshold: float = SIM_FLAG, base: Iterable[Path] = (TEMPLATE,)
                      ) -> list[dict]:
    """Fingerprints of the `base` files (the kit's bot.py template every team starts from)
    are removed from the teams' before comparing, so shared boilerplate doesn't count."""
    common: set[int] = set()
    for b in base:
        if Path(b).exists():
            common |= fingerprints(code_of(Path(b)))
    fps = {t: fingerprints(code_of(p)) - common for t, p in teams.items()}
    rfps = {r: fingerprints(code_of(p)) for r, p in (refs or {}).items()}
    rows = []
    names = sorted(fps)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            rows.append({"a": a, "b": b, "kind": "team-team",
                         "score": round(similarity(fps[a], fps[b]), 3)})
        for r in sorted(rfps):
            rows.append({"a": a, "b": r, "kind": "team-reference",
                         "score": round(similarity(fps[a], rfps[r]), 3)})
    flagged = [r for r in rows if r["score"] >= threshold]
    return sorted(flagged, key=lambda r: -r["score"])


def reference_corpus(d: Path) -> dict[str, Path]:
    out = {}
    for p in sorted(d.iterdir()):
        if p.is_dir() or p.suffix == ".py":
            out[p.stem if p.is_file() else p.name] = p
    return out


# ----------------------------------------------------------------------------- command

def run_anticheat(args, cfg) -> int:
    from arena.store import Store
    res = Path(args.results or cfg["run"]["results_dir"])
    out_dir = res / "anticheat"
    out_dir.mkdir(parents=True, exist_ok=True)
    report: dict = {"engine": None, "similarity": None}
    lines = ["Anti-cheat evidence: for a human to read. Nothing here is proof on its own."]

    if args.stockfish:
        analyse, close = stockfish_analyser(args.stockfish, args.depth)
        try:
            if args.pgn:
                moves = game_moves_from_pgn(Path(args.pgn), args.skip_plies)
            else:
                files = sorted(p for p in (res / "games").glob("*.json") if p.stem.count(".") == 0)
                swiss = re.compile(r"^S\d+-")          # SF1-G1 is a semi-final
                if args.phase == "knockout":
                    files = [p for p in files if not swiss.match(p.stem)]
                elif args.phase == "swiss":
                    files = [p for p in files if swiss.match(p.stem)]
                moves = (m for f in files for m in game_moves_from_json(f))
            stats = engine_report(moves, analyse)
        finally:
            close()
        rows = sorted((s.to_dict() for s in stats.values()), key=lambda r: -r["top1"])
        med_top1 = statistics.median([r["top1"] for r in rows]) if rows else 0
        med_acpl = statistics.median([r["acpl"] for r in rows]) if rows else 0
        report["engine"] = {"depth": args.depth, "field_median_top1": med_top1,
                            "field_median_acpl": med_acpl, "teams": rows}
        lines.append("")
        lines.append(f"Engine match (depth {args.depth}; flag: top1 >= {TOP1_FLAG:.0%} and "
                     f"ACPL <= {ACPL_FLAG:g} over >= {MIN_MOVES} moves; field median top1 "
                     f"{med_top1:.0%}, ACPL {med_acpl:.0f}):")
        for r in rows:
            lines.append(f"  {'FLAG ' if r['flagged'] else '     '}{r['team']:<24} "
                         f"moves {r['moves']:>4}  top1 {r['top1']:.0%}  top3 {r['top3']:.0%}"
                         f"  ACPL {r['acpl']:.0f}")
    else:
        lines.append("")
        lines.append("Engine match skipped (pass --stockfish PATH).")

    subs = Path(cfg["run"]["submissions_dir"])
    teams: dict[str, Path] = {}
    if (res / "tournament.db").exists():
        store = Store(res)
        for t in store.teams():
            src = Path(t.snapshot) if t.snapshot else subs / t.team_id
            if src.is_dir():
                teams[t.team_id] = src
        store.close()
    refs = reference_corpus(Path(args.refs)) if args.refs else {}
    sim = similarity_report(teams, refs, args.threshold)
    report["similarity"] = {"threshold": args.threshold, "teams": len(teams),
                            "references": len(refs), "pairs": sim}
    lines.append("")
    lines.append(f"Code similarity ({len(teams)} teams, {len(refs)} references; pairs with "
                 f"score >= {args.threshold:g}):")
    lines += [f"  {r['score']:.2f}  {r['a']}  ~  {r['b']}  ({r['kind']})" for r in sim] \
        or ["  none"]
    (out_dir / "report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    text = "\n".join(lines)
    (out_dir / "report.txt").write_text(text + "\n", encoding="utf-8")
    print(text)
    print(f"\nwritten to {out_dir}")
    return 0
