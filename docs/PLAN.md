# Chess Bot Hackathon Arena: System Plan

## Context

Builders Club is running a chess-bot hackathon: about 15 teams spend 3 hours writing a Python bot, then an automated tournament runs for about an hour.

**Laptop:**
- Intel Core Ultra 7 155U: 2P + 8E + 2LP cores, 14 threads, 15 W
- 15.5 GB RAM
- Docker Desktop 28.3 on WSL2 (14 vCPUs, ~7.5 GB)
- an **Ubuntu 24.04 WSL2 distro** with Python 3.12.3 and the Docker CLI already working

The same setup must run unchanged on an 8 vCPU EC2 fallback. Budget ≈ £10.

The repo is empty apart from 10 vendored skills (`.claude/skills/`, commit `16cb62d`, pushed). This plan covers everything else:
- starter kit
- submission checker
- Docker sandbox and referee
- Swiss and knockout tournament engine
- admin CLI
- live 4-board display
- adjustable parallelism
- anti-cheat tool
- tests, a dry run and a timing study
- a one-command demo

A read-only red-team critique of the first draft found 19 issues, including two real holes: a bot could think on its opponent's time, and the wrong python-chess draw API was used. Their fixes are folded in below.

**Working agreements (yours):**
- On approval, this plan is saved as `docs/PLAN.md` and committed before any implementation.
- `docs/PROGRESS.md` holds completed milestones, the current milestone, next steps, open decisions, known issues and unmerged subagent branches. It is updated and committed at every milestone and before stopping. A fresh session must be able to resume from PLAN + PROGRESS + git history alone.
- Commit after each working change with conventional messages. Push after each milestone passes verification. Never force-push or rewrite history.

---

## Execution approach (revised 2026-12-01, overrides §4.3 and the per-task reviewer column in §4.2)

To reduce usage, the remaining work is done **natively in one session, with Sonnet as the main model, one milestone at a time**:
- **No implementation subagents and no per-task reviewer subagents.** The session writes the code itself, test-first, following the existing briefs in `docs/briefs/` as specs (or writing a short spec where none exists).
- **Verification:** run the tests after each milestone (fast suite on Windows; `-m docker` suite and the Linux-only tests in WSL). Commit and push only when they pass. One final review at the end (M13).
- **Only two exceptions:**
  - **One Opus subagent** for the security review of the sandbox and referee: T07a fix-round completion, plus the scheduler's container lifecycle. Run it once, after M2 and M6 are both done, or once per milestone if needed.
  - **Haiku subagents only for bulk mechanical tasks**, such as generating test bots or large fixture sets.
- **Branches:** work directly on `main`, or on one short-lived branch per milestone, merged when its tests pass. No worktrees. The exception is the existing branch `task/T07a-sandbox`, which holds unfinished work; finish it, then merge.
- The model and effort columns in §4.1/§4.2 are historical for completed tasks.
- `docs/PROGRESS.md` stays the single source of truth for resuming.

---

## 0. Rules and defaults

✅ = confirmed by you. Everything else is a default you can override.

| Topic | Decision |
|---|---|
| ✅ Submission | Folder of `.py` files with `bot.py` at the root; helper modules allowed. Handed in as a zip or folder (`arena import`) |
| ✅ Code provenance | Teams' own work. AI-generated code is fine. Copying or forking an existing bot or engine (including another team's) is banned. Flagged by a similarity check for human review |
| ✅ Bye | 1 game point (like a 1–1 draw) |
| ✅ Armageddon | Higher Swiss seed gets Black (draw odds). White 30 s + 0.5, Black 20 s + 0.5 |
| ✅ Pacing | The referee holds each move until ≥0.25 s after the previous one before passing the turn. The hold is off both clocks, and both bots are frozen during it |
| Score | Game points: win 1, draw ½, loss 0. Two games per pairing, so max 2 per round |
| Colour balance | Automatic: every pairing plays both colours from the same opening |
| Round-1 seeding | Seeded random draw (seed in `arena.toml`, printed, reproducible) |
| Openings | 10 fixed 4–6-ply lines. Swiss round r uses opening r for every board. QF 5, SF 6, Final 7 and 8, Armageddon 9. Opening 10 and the start position for smoke tests |
| Game end | `board.outcome()` (no claims) catches mate, stalemate and insufficient material. `board.is_repetition(3)` and `board.is_fifty_moves()` give automatic draws. A ply cap of 150 counts from the initial position, book plies included; mate on the last ply still wins. `claim_draw=True` is deliberately **not** used: it would end games on draws the side to move hadn't chosen |
| Losses | Illegal move (including a missing promotion piece), crash/EOF, malformed or oversized output, a non-`chess.Move` return, an unsolicited message, or a flag. Flag = loss even against a lone king, as you specified (FIDE would score it a draw) |
| Not a loss | Infrastructure faults: docker exit 125/126/127, a container that fails to start, a worker crash. The game is **aborted and re-queued**; after 2 retries it becomes `needs_admin` |
| Tiebreaks | Buchholz → head-to-head (only when every pair in the tied group has played; re-applied to sub-groups) → Sonneborn-Berger → wins → seeded lot. Unplayed rounds (bye, forfeit, voided) count in Buchholz as a virtual opponent with the team's **own final score**, and add 0 to Sonneborn-Berger |
| Knockout | Top 8 seeded 1v8, 4v5, 2v7, 3v6. QF and SF are 2 games, Final 4, ties go to Armageddon. With 5–7 eligible teams it's an 8-slot bracket with byes for the top seeds; with 4, straight to the semi-finals |
| Disqualify | Removed from future pairings. Completed games stand. Unstarted games in an already-paired round become forfeit wins (2 points) for the opponents, unplayed for tiebreaks. A game in progress is forfeited. The DQ'd team's score is frozen. In the knockout the opponent advances. `--void` annuls all their games: each past opponent gets the bye value for that round, unplayed for tiebreaks |
| Pause | `pause` lets running games finish and starts nothing new. `pause --now` aborts them and re-queues |
| Sandbox Python | 3.12 (`python:3.12-slim` pinned by digest) + `chess==1.11.2` |
| Smoke tests | 2 games vs random with a 40-ply cap, run on a rolling basis as submissions arrive during the build hours, not all at the deadline |

---

## 1. Repo structure

```
chessbot-hackathon/
├── CLAUDE.md                 # orchestration rules (read PROGRESS → PLAN first; worktrees; Docker safety; commits; effort overrides)
├── arena.toml                # config: parallel=4 (1–8), TC, seed, ports, sandbox limits, module allowlist
├── pyproject.toml            # pytest (markers: docker, slow), ruff
├── requirements.txt          # organiser runtime: chess==1.11.2
├── requirements-dev.txt      # pytest, playwright (display tests only)
├── .gitignore  .gitattributes # eol=lf everywhere (CRLF breaks container scripts)
├── .claude/
│   ├── skills/               # done: 10 skills + SOURCES.md
│   └── agents/               # 9 project subagents (§4.1)
├── docs/
│   ├── PLAN.md  PROGRESS.md
│   ├── PROTOCOL.md           # wire protocol + display event schema (contract)
│   ├── RUNBOOK.md            # event day: setup, start, pause, parallelism, recovery, EC2 fallback
│   ├── TIMING.md             # timing study at 4/3/2
│   ├── briefs/Txx.md         # self-contained task briefs
│   └── reports/Txx.md        # implementer + reviewer reports (resumability)
├── scripts/
│   └── setup_ubuntu.sh       # one script for WSL Ubuntu 24.04 and EC2 Ubuntu 24.04 (user-data)
├── starter_kit/              # given to participants; never imports arena/
│   ├── README.md             # rules, TC, submission format, banned techniques, FAQ
│   ├── requirements.txt      # chess==1.11.2 (+ vendored distribution for offline install)
│   ├── bot.py                # commented template
│   ├── bots/random_bot.py  greedy_bot.py  minimax_bot.py
│   ├── play.py               # python play.py A B [--games N] — no Docker, any OS
│   ├── check.py              # self-check: same static rules + 2 local games vs random
│   └── harness/              # shared core, single source of truth (arena imports it)
│       ├── protocol.py       # message schema, bounded read, validation
│       ├── runner.py         # bot-process loop: import bot.py, call get_move, capped print sink
│       ├── supervisor.py     # trusted in-container parent: owns referee pipes, pings, SIGSTOP/SIGCONT (Linux only)
│       ├── clock.py          # Fischer clock, charge/flag logic
│       ├── game.py           # referee loop: turns, legality, termination, pacing, PGN, events
│       ├── transport.py      # Transport ABC + SubprocessTransport (used by play.py)
│       ├── openings.py       # the 10-line book
│       └── rules.py          # static AST rules (check.py and the arena checker share them)
├── arena/                    # organiser only
│   ├── __main__.py  cli.py   # python -m arena <command>
│   ├── config.py  models.py  # models.py = shared dataclasses (contract, written in T00a)
│   ├── sandbox/Dockerfile  docker_transport.py  cpus.py
│   ├── checker.py            # file rules + AST rules + sandbox smoke test → reports
│   ├── store.py              # SQLite (WAL) + PGN/JSON writers
│   ├── swiss.py  standings.py  knockout.py
│   ├── scheduler.py          # CPU slots, game worker processes, container lifecycle, pause/parallelism
│   ├── tournament.py         # phase state machine, DQ/void/rerun/forfeit
│   ├── server.py             # stdlib ThreadingHTTPServer: static, /api/state, /events (SSE)
│   ├── web/                  # index.html app.js board.js style.css pieces/*.svg (vendored, offline)
│   ├── bench_timing.py       # timing study + timing-report
│   └── anticheat.py          # Stockfish match rate + code similarity
└── tests/
    ├── unit/                 # clock, game, protocol, rules, swiss, standings, knockout, store, tournament
    ├── integration/          # sandbox containment, supervisor freeze, checker, SSE, resume
    ├── frontend/             # Playwright smoke (webapp-testing skill)
    └── dummy_bots/           # generator + broken and malicious bot templates
gitignored: submissions/ results/ logs/ *.pgn *.db* .worktrees/ .venv/ venv/ dist/ __pycache__/
            .pytest_cache/ *.tar stockfish*/ .claude/settings.local.json
```

`arena/__init__.py` puts `starter_kit/` on `sys.path`, so `import harness` works without a packaging step.

---

## 2. Key design decisions and trade-offs

### 2.1 Topology: the referee runs on Linux on both machines
```
 Laptop: WSL2 Ubuntu 24.04 (EC2: Ubuntu 24.04)              Docker engine (same WSL2 VM / native)
 python -m arena start
  ├─ main process: tournament state machine · scheduler · SQLite · SSE :8000 ──► browser on Windows (localhost)
  ├─ game worker 1 (own OS process) ── docker run -i stdio ──► [W: tini → supervisor → bot]  cpuset=1
  │                                 ── docker run -i stdio ──► [B: tini → supervisor → bot]  cpuset=1
  ├─ game worker 2 … N                                          cpuset=2 … N
  └─ vCPU 0 left for referee, dockerd and the browser proxy
```
- **Why Linux on the laptop.** The referee stays out of Windows' named-pipe → Docker Desktop backend hop, Windows signal and process quirks, and 9p bind mounts. The referee and Docker CLI run in the same WSL2 VM as the engine, so it's the identical code path to EC2 ("runs unchanged" becomes literally true). Your Ubuntu distro is already set up, and the browser reaches `localhost:8000` through WSL port forwarding.
- **Repo location.** The event checkout is cloned into WSL's ext4 home, not `/mnt/c`: SQLite WAL on drvfs is unsafe and mounts there are slow.
- **Kept portable.** The referee uses threads plus subprocesses (no `select` on pipes), so Windows-host mode still works as a fallback. The first task (T00c) measures latency for both and confirms the choice before the Transport interface is frozen.
- **CPU count** comes from `docker info --format '{{.NCPU}}'`, not `os.cpu_count()`.
- **One OS process per live game.** There's no shared GIL or event loop, so one game's writes or SSE broadcasts can't delay another game's timestamps.
- **Admin CLI ↔ runner go only through SQLite** (commands table and control row). This works whether the runner is up or down, with no network admin surface.
- **Development.** Code and unit tests run from this Windows checkout. Docker tests and the demo run through `wsl -d Ubuntu`.

### 2.2 Sandbox (security boundary)
- **One container per bot per game.** Long-lived, started before the clock runs, removed after. A container per move would cost ~1 s each.
- **Flags:**
  - Your list: `--network=none`, `--memory=512m`, `--cpus=1`, `--cpuset-cpus=<slot cpu>`, non-root `--user 10001:10001`, read-only submission mount, no other host mounts.
  - Added: `--memory-swap=512m`, `--pids-limit` set to the exact count (tini + supervisor + bot = 3, tested; forks and threads then fail), `--read-only`, `--tmpfs /tmp:size=16m,noexec`, `--cap-drop=ALL`, `--security-opt=no-new-privileges`, `--ulimit nofile=64`, `--log-driver=none` (otherwise attached output is stored on disk), `--init`.
  - Mount: `-v <snapshot>:/bot:ro` only. Labels `arena.managed=1`, `arena.run=<run-id>`, `arena.game=<id>`.
- **No `--rm`.** On exit the worker runs `docker inspect` (to read `OOMKilled`) and then `docker rm -f`, and a slot's CPU is reused only once removal is confirmed. Startup and resume sweep stale containers by label. In Windows-host mode, docker.exe is spawned in its own process group so Ctrl+C can't orphan containers.
- **Immutable snapshots.** Each accepted submission is copied to `results/snapshots/<team>-<sha8>/` (`chmod -R a+rX`; on native Linux the mount keeps host permissions) and that copy is what gets mounted. A team re-submitting mid-event changes nothing, and `rerun` uses identical code.
- **Image** `arena-bot:<hash>`: `python:3.12-slim` pinned by digest, `chess==1.11.2`, the harness baked in, non-root, no compilers. Built and pre-pulled before the event, so no venue network is needed.
- **Your other images and containers are never touched.** Cleanup targets only `label=arena.managed=1`, and never `prune` (the `docker-destructive-guardrails` skill enforces this for agents).

### 2.3 Referee ↔ bot protocol (JSON Lines over the container's stdin/stdout, frozen in `docs/PROTOCOL.md`)
```
ref → sup  {"t":"hello","v":1}           sup spawns bot child; bot imports bot.py
sup → ref  {"t":"ready","v":1}           (10 s budget from hello; off-clock; White then Black, never both at once)
ref → sup  {"t":"ping","id":7}           sup → ref {"t":"pong","id":7}     ← answered by the trusted supervisor
ref → sup  {"t":"go","id":8,"fen":"<start fen>","moves":["e2e4",…],"time_left":28.734,"inc":0.5}
sup → ref  {"t":"move","id":8,"uci":"g1f3"} | {"t":"error","id":8,"kind":"exception|bad_return|crash","msg":"<tail>"}
ref → sup  {"t":"quit"}
```
- **Trusted supervisor + untrusted bot child (the critique's key fix).**
  - `supervisor.py` owns the referee pipes, answers pings itself, and sets itself non-dumpable (`PR_SET_DUMPABLE=0`), so the bot can't ptrace it or read its fds.
  - It spawns `runner.py` + `bot.py` as a child that holds only a private protocol pipe pair and a log pipe for its stdout and stderr.
  - The moment it reads the bot's reply, it **SIGSTOPs the bot's process group**, and only SIGCONTs it just before forwarding the next `go`.
  
  Even a bot that writes its move early from inside `get_move` and keeps searching is frozen during the opponent's turn and the pacing hold. Combined with the exact `--pids-limit`, pondering is impossible. Both bots can then safely share one pinned CPU.
- **Bot output can't touch the protocol or the referee.** `print()` goes to the log pipe, which the supervisor drains continuously, keeping the first 64 KB per game and dropping the rest. The runner also swaps `sys.stdout` for a capped in-process sink, so flooding costs almost nothing and never reaches the Docker attach stream.
- **Fresh board each turn**, rebuilt from the start FEN plus the move list, so `move_stack` and repetition checks work and the bot may mutate it freely.
- **Bounded, strict parsing on both hops.**
  - Reads use `readline(65537)`; a longer line, a JSON error (including deep nesting raising `RecursionError`), the wrong `id`, an unsolicited message or an illegal move all count as a loss with a precise reason.
  - A referee-side exception aborts the game as an infrastructure fault rather than scoring it.
  - A game that crashes its worker twice becomes `needs_admin`, so resume never loops on a poison game.
- **`play.py` on Windows/Mac/Linux** runs `runner.py` directly as a subprocess without the supervisor (Windows has no SIGSTOP; local tests don't need anti-pondering). The protocol and clock are otherwise identical.

### 2.4 Timing accuracy
- **The referee's clock is authoritative.** Host `time.perf_counter()` runs from writing `go` to reading the reply line. A dedicated reader thread per pipe stamps the time as the line arrives. Bot-side timings are diagnostics only.
- **Transport allowance.** 10 pings per container at game start, answered by the supervisor so the bot can't inflate them. The median round trip is subtracted from each move (floored at 0, capped at 30 ms).
- **Clock arithmetic.** `charged = max(0, elapsed − allowance)`. A bot flags if `charged > time_left`; otherwise `time_left −= charged; time_left += inc`. The deadline is `time_left + allowance`; when it expires, the container is killed. There's no hidden grace period, and the README advises a ≥0.2 s margin. The clock and game loop take an injectable `now()`, so unit tests are exact and never sleep.
- **CPU slots.** A slot is a CPU object with a busy flag. Both bots of a game are pinned to the slot's CPU, which is safe because they alternate turns and the idle one is frozen. N is clamped to `NCPU − 1` with a warning.
- **Honest caveat about this laptop.** WSL2 vCPUs float across the 155U's P, E and LP-E cores at Windows' discretion. Pinning isolates games from each other but can't equalise core speed, and compute per second may differ 1.5–3× between core types.
  - Mitigations: run plugged in on Windows "Best performance"; both bots of a game share one vCPU, which keeps fairness within a game; T07b and T15 measure the spread at 4, 3 and 2 and recommend a level.
  - EC2 `c7a.2xlarge` (8 physical cores, no SMT) gives uniform cores.
- **Measure early.** T00c measures the topology before T01 freezes Transport. T07b repeats a small timing check right after the sandbox exists, while the topology can still change.

### 2.5 Submission checker (`python -m arena check`)
The checker exists for fairness and to help beginners; **security comes from the container plus the supervisor**.
1. **File rules.**
   - Only `.py` files (recursive), `bot.py` at the root.
   - Total ≤1 MB, ≤50 files.
   - No symlinks or odd filenames.
   - UTF-8, with any PEP 263 coding cookie required to be utf-8 (blocks the `utf-7` hiding trick).
   - No team module named after a stdlib module, `chess` or `harness` (the runner also appends `/bot` to the end of `sys.path`).
2. **AST rules** (`harness/rules.py`, shared with the participants' `check.py`). Each finding gives file:line, a rule ID and a fix hint.
   - **Module allowlist, not a denylist.** Allowed:
     - `chess` and `chess.pgn`
     - `math`, `random`, `time`, `itertools`, `functools`, `collections`, `heapq`, `bisect`, `dataclasses`, `enum`, `array`, `copy`, `statistics`, `string`, `re`
     - `typing` (minus `get_type_hints`)
     - `operator` (`attrgetter`/`methodcaller` only with literal non-dunder arguments)
     - `sys` (`setrecursionlimit`, `getrecursionlimit`, `maxsize`, `getsizeof`, `version_info`)
     - `os.path`
     - the team's own modules
     
     Everything else is rejected, including `subprocess`, `os.system`/`os.popen`, `socket`, `ctypes`/`_ctypes`, `multiprocessing`, `threading`/`_thread`, `signal`/`_signal`, `asyncio`, `posix`, `_posixsubprocess`, `importlib`/`_imp`, `pickle`, `marshal`, `timeit`, `cProfile`, `pydoc`, `gc`, `inspect`, `builtins`, `chess.engine`, `chess.polyglot`, `chess.syzygy` and `chess.gaviota`. Organisers can extend the list in `arena.toml` on the day.
   - **Banned builtins:** `__import__`, `exec`, `eval`, `compile`, `globals`, `locals`, `vars`, `breakpoint`, and `getattr`/`setattr`/`delattr`/`hasattr` unless called directly with a literal non-dunder name. Any non-call reference to these names (aliasing like `g = getattr`) is also banned.
   - **Banned attributes:** dunders outside a small allowlist (`__init__`, `__name__`, `__class__`, `__doc__`, `__len__`, `__iter__`, `__next__`, `__eq__`, `__lt__`, `__hash__`), anything starting with `f_`/`tb_`/`gi_`/`cr_`/`ag_` (frame walking), and string literals shaped like dunders.
3. **Smoke test in the real sandbox.** 2 games vs random (start position and opening 10), 40-ply cap, real clock. Reported clearly:
   - crash, with a traceback tail
   - illegal or invalid move, with the move and FEN
   - flag, with the move number and time used
   - OOM (`OOMKilled`)
   - import or startup timeout
   - slowest and average move time
   
   Output goes to the console plus `results/checks/<team>.{json,txt}`; the `.txt` is ready to paste back to the team. `--allow-unchecked` (dry run only) admits a bot that failed the static checks, to prove the sandbox contains it.

### 2.6 Tournament engine (pure functions, test-first)
- **`swiss.py`.**
  - Bye first: the lowest-ranked team without a bye whose removal leaves the rest pairable.
  - Then exhaustive backtracking (trivial at n≤16) minimising Σ(score difference)², with rematches forbidden and floats allowed.
  - Equal-cost ties break on the top-half vs bottom-half preference, then the seed, so pairings are reproducible and not an artefact of search order.
  - Game 1's White alternates by history.
- **`standings.py`.** Everything (score, Buchholz, head-to-head, SB, wins, lot) is derived from the game records every time, so `rerun`, `dq` and `--void` need no special-case bookkeeping.
- **`knockout.py`.** Seeding, byes for brackets of 5–7, match scoring, Armageddon trigger and colours, advancement, bracket JSON.

### 2.7 Persistence, resume, admin CLI
- **`results/tournament.db`** (SQLite, WAL) holds teams, phases, rounds, pairings, games (`queued`/`running`/`done`/`aborted`/`void`/`needs_admin`, with retry count), events, control (paused, parallel) and commands.
- **Write order on game end:** the PGN (with `[%clk]` and `[%emt]` comments) goes to `results/pgn/<game>.pgn` (fsync), then it's appended to `all_games.pgn`, then `results/games/<game>.json` (every move, both clocks, referee and bot timings), then one transaction commits the result. A crash loses only games in progress.
- **Resume:** anything left `running` is re-queued. Next-round pairings are generated once and stored, so resume is deterministic.
- **Commands:**
  - `python -m arena start [--parallel N] [--fresh]` (starts or resumes)
  - `status`
  - `pause [--now]` / `resume`
  - `set-parallel N`
  - `rerun GAME_ID` (refused once dependent pairings exist, unless `--force`)
  - `dq TEAM [--void] --reason ...`
  - `import ZIP|DIR --team NAME`
  - `check [TEAM]`
  - `export`
  - `demo`, `dryrun`, `bench-timing`, `timing-report`, `export-kit`, `anticheat`

### 2.8 Adjustable parallelism
- `--parallel N` overrides `arena.toml` `parallel` (default 4, validated 1–8, clamped to `NCPU − 1`) and is stored in the DB, so it survives restarts.
- `set-parallel N` works live and while paused:
  - raising N opens new slots immediately
  - lowering N lets surplus slots finish their current game and close
  - a draining slot's CPU is never double-booked
  
  No restart, no lost results. An SSE `layout` event resizes the board grid.

### 2.9 Live display (SSE, not WebSockets)
- **Why SSE.** Traffic is strictly server→browser (admin is the CLI). `EventSource` auto-reconnects. It runs on the stdlib HTTP server with zero dependencies. WebSockets would need a library or hand-written framing for nothing.
- **Events:** `snapshot` (on connect), `game_start`, `turn` (sent at `go`, so the client only ticks a clock while a bot is really thinking), `move` (uci, san, both clocks, ply), `game_end` (result, reason), `layout`, `standings`, `bracket`, `status`. Each client gets a bounded queue and is dropped if it stalls, so the scheduler can never block on a browser.
- **Frontend.**
  - Vanilla HTML/CSS/JS, no framework and no CDN, vendored SVG pieces.
  - Pieces are absolutely positioned and moved by CSS `transform` transitions (~200 ms, GPU-composited): castling, en passant, captures and promotion, move by move.
  - Each card shows Black's name and clock above the board and White's below.
  - When a game ends, a result banner holds for 4 s on the display only (the slot is already starting its next game), then the next game loads.
  - Grid layouts: 1→1×1, 2→2×1, 3–4→2×2, 5–6→3×2, 7–8→4×2.
  - Tabs switch between Boards, Standings (with tiebreak columns) and Bracket.
  - All team-supplied text is rendered with `textContent` (no XSS on the projector).
  - `prefers-reduced-motion` is respected.

### 2.10 Starter kit
- **`bot.py`** is a heavily commented template. **Baselines:**
  - `random_bot`
  - `greedy_bot` (best capture by material value, MVV-LVA, else random)
  - `minimax_bot` (alpha-beta, material eval, depth 2 by default, 3 when time allows)
- **`play.py`** uses the same runner, protocol and clock through subprocesses, prints the PGN plus a W/D/L summary, and works on any OS after `pip install chess==1.11.2`.
- **`check.py`** runs the same static rules plus a local smoke test.
- **`README.md`** is written alongside the kit (T18a) because `export-kit` bundles it. It covers:
  - rules, TC, game end and losses
  - sandbox limits (Python 3.12, 512 MB, 1 CPU, no network, no file writes, 10 s import budget)
  - submission format, banned techniques with reasons, the provenance rule
  - time-management tips and an FAQ
- **`python -m arena export-kit`** builds `dist/starter_kit.zip`, including the python-chess distribution for offline install.

### 2.11 Anti-cheat (optional, post-event)
`python -m arena anticheat --stockfish PATH [--phase knockout]`. Both parts produce evidence for a human, never an automatic DQ.
- **Engine use.** Analyses non-book, non-forced moves at a fixed depth and reports top-1/top-3 match rate and average centipawn loss per bot against the baseline and field medians. It flags `top1 ≥ 70% and ACPL ≤ 20 over ≥40 moves`.
- **Copied bots.** Normalised token fingerprints (MOSS-style winnowing) compare every pair of teams and each team against a reference corpus of well-known open-source Python engines, which you'd download before the event. It reports ranked pairs above a threshold. AI-written code can resemble well-known engines, so a high score is a prompt to read the code, not proof.

---

## 3. Milestones (build order, each with verification)

Contracts (`arena/models.py`, `docs/PROTOCOL.md`, the display event schema) are written in T00a so that parallel waves never block on each other.

| # | Milestone | Tasks | Verification (must pass before push) |
|---|---|---|---|
| M0 | Bootstrap, contracts, topology spike | T00a–c | `pytest` collects and passes the import smoke test; `git check-ignore results submissions .worktrees` all ignored; `/agents` lists 9 agents; spike numbers (Windows-host vs WSL round trip p50/p99 with 4 concurrent containers, python3.12+chess thread count, `--log-driver none` attach works) recorded in PROGRESS; PLAN and PROGRESS committed |
| M1 | Harness core | T01 | Unit tests: every termination type; `outcome()` + `is_repetition(3)` + `is_fifty_moves()`; flag boundary (`=` vs `>`); increment; allowance cap; pacing hold off-clock; crash/EOF/garbage/oversized line/deep JSON/wrong id/unsolicited/illegal/promotion-less; print-flooding bot. A subprocess bot that sleeps past its time flags within deadline + 0.5 s |
| M2 | Sandbox | T07a, T07b | `pytest -m docker`: no network; read-only FS; can't write `/bot`; non-root; only `/bot` mounted; OOM → `OOMKilled` reported; infinite loop → flag + container gone; fork and thread attempts fail; **early-reply ponderer is frozen** (CPU-time counter doesn't advance during the opponent's turn); stdout flood doesn't affect the other game's latency; zero `arena.managed` containers left. T07b mini timing check at N=4. **Opus security review passes** |
| M3 | Rules engine | T02–T04 | Swiss: 2,000 seeded random result sets for n=8…16 × 4 rounds: no rematch, no second bye, bye goes to the lowest eligible team, always pairable, reproducible. Tiebreaks, DQ/void/forfeit/bye fixtures and the bracket (8 and 5–7 teams) match hand-computed answers |
| M4 | Starter kit | T08, T09, T18a | `play.py minimax random --games 4` on Windows py3.14 **and** py3.12: completes, minimax ≥3.5/4, greedy beats random; exported zip works in a fresh venv; README reviewed against the §0 rules |
| M5 | Checker | T05, T11 | Corpus of ≥60 good and bad samples, including every critique bypass (posix, `_ctypes`, attrgetter dunder, aliasing getattr, frame walking, `typing.get_type_hints`, `utf-7` cookie, a `json.py` shadowing stdlib); smoke reports correct for crasher, illegal mover, flagger, OOM. **Opus security review passes** |
| M6 | Tournament runner | T10a–d | Fake-transport 15-bot tournament completes. A forced runner kill mid-round 2, then restart: no lost or duplicate games, final standings identical to an uninterrupted run with the same seed. Live `set-parallel` 4→2→6; `pause`/`--now`/`rerun`/`dq`/`--void`; injected infrastructure faults re-queue (not a loss) and a poison game ends in `needs_admin`. No double-booked CPU |
| M7 | Live display | T06, T12 | Playwright: N∈{1,2,4,8} boards; a `move` event animates a piece (its transform transitions; no jump); the result banner shows, then the next game loads; Standings and Bracket tabs; SSE reconnects after a server restart; a hostile team name renders as text. Then a manual Chrome check with screenshots for you |
| M8 | Integration and demo | T14 | `python -m arena demo --parallel 4` shows 4 sandboxed baseline games live; `--parallel 2` and live `set-parallel 2` resize the grid. **Opus integration review** |
| M9 | Dry run | T13, T16 | `python -m arena dryrun` with 15 dummy bots (passes below) exits 0 with an assertion report |
| M10 | Timing study | T15, T16 | `bench-timing --levels 4,3,2` on the laptop → `docs/TIMING.md`: referee-vs-bot overhead (median/p95/p99/max), compute spread for identical work across slots (CV, min/max), calibrated round trip, recommended N. Target p99 <20 ms at N=4 |
| M11 | Linux/EC2 readiness | T21 | `scripts/setup_ubuntu.sh` takes a clean WSL distro (and an EC2 user-data run) to green `pytest -m docker` + demo. An EC2 rehearsal is your step (your AWS account); I'll give exact commands and a cost cap |
| M12 | Anti-cheat | T17 | Flags a planted PGN of Stockfish top moves and a renamed copy of a reference engine; doesn't flag minimax or two independent baselines |
| M13 | Docs, final review, live demo | T18b, T19, T20 | RUNBOOK and TIMING reviewed; final Opus review clean; the live 4-board demo run with you; push and tag `v1.0-event` |

The M9 dry run has two passes:
1. **Checker pass:** the banned-import and provenance-trick bots are rejected with the right reasons.
2. **Tournament pass:** all 15 admitted (`--allow-unchecked`) and the tournament completes:
   - every broken or malicious bot loses each game with the expected termination reason
   - standings recomputed independently from the PGNs match
   - one forced runner kill + resume
   - no leftover containers, and the host's other Docker images untouched

---

## 4. Subagents and tasks

### 4.1 Agent definitions (`.claude/agents/*.md`, committed)

The `effort` frontmatter field is supported (docs: low–max). Implementers get no Agent tool, so they can't spawn subagents.

| Agent | Model | Effort | Tools | Why this tier |
|---|---|---|---|---|
| `scaffolder` | haiku | low | Read, Write, Edit, Glob, Bash | Boilerplate, CLI wiring and docs from an exact outline; review catches slips |
| `test-runner` | haiku | low | Read, Grep, Glob, Bash | Runs pytest, ruff and the dry run and summarises failures; no edits, no judgment |
| `bot-maker` | haiku | low | Read, Write, Glob, Bash | Writes dummy and malicious bots from my exact behaviour list |
| `implementer` | sonnet | medium | Read, Write, Edit, Glob, Grep, Bash | Well-specified modules with hand-computed tests (TDD skill) |
| `frontend-implementer` | sonnet | medium | same; skills `frontend-design`, `webapp-testing` | Board animation and layout need taste and browser checks |
| `reviewer` | sonnet | medium | Read, Grep, Glob, Bash (read-only git, pytest) | Spec and quality gate; a mid-tier floor, since Haiku reviewers take 2–3× the turns |
| `systems-engineer` | opus | high | Read, Write, Edit, Glob, Grep, Bash | Protocol, supervisor, clocks, sandbox, scheduler lifecycle, timing |
| `security-reviewer` | opus | high | Read, Grep, Glob, Bash (may run escape attempts in the sandbox) | Adversarial review of the runner/supervisor, sandbox, scheduler cleanup and checker |
| `integration-reviewer` | opus | high | Read, Grep, Glob, Bash | Whole-system review at M8 and M13; timing-methodology review |

Per-dispatch effort overrides (recorded in `CLAUDE.md`, so they're authorised): T10c and T14 run `implementer` at **high**. State-machine edge cases (DQ/void/rerun across paired rounds) and end-to-end wiring are where a medium pass most often looks right and is wrong.

### 4.2 Task table

| ID | Task | Agent | Model | Effort | Reviewer | Depends on | Wave |
|---|---|---|---|---|---|---|---|
| T00a | Agents, `CLAUDE.md`, `models.py`, `PROTOCOL.md`, event schema, briefs, malicious-bot spec | orchestrator (me) | opus | xhigh | — (you approved the plan) | approval | 0 |
| T00b | `.gitignore`, `.gitattributes`, pyproject, requirements, skeletons, `arena.toml` | scaffolder | haiku | low | reviewer | T00a | 0 |
| T00c | Topology and latency spike (measurement only, no merged code) | systems-engineer | opus | high | orchestrator checks the raw numbers | T00a | 0 |
| T01 | Harness: protocol, runner, supervisor, clock, game loop, SubprocessTransport, openings + tests | systems-engineer | opus | high | security-reviewer | T00 | A |
| T02 | Swiss pairing + bye | implementer | sonnet | medium | reviewer | T00 | A |
| T03 | Standings + tiebreaks (incl. bye/forfeit/void fixtures) | implementer | sonnet | medium | reviewer | T00 | A |
| T04 | Knockout bracket, byes, Armageddon | implementer | sonnet | medium | reviewer | T00 | A |
| T05 | Static AST rules + ≥60-sample corpus | implementer | sonnet | medium | security-reviewer | T00 | A |
| T06 | Display frontend against a mock SSE feed | frontend-implementer | sonnet | medium | reviewer | T00 (event schema) | A |
| T08 | Bot template + 3 baselines | implementer | sonnet | medium | reviewer | T00 | A |
| T07a | Docker sandbox: Dockerfile, DockerTransport, CPU slots, calibration, containment + freeze tests | systems-engineer | opus | high | security-reviewer | T01 | B |
| T07b | Mini timing check at N=4 (go/no-go on topology) | systems-engineer | opus | high | integration-reviewer | T07a | B |
| T09 | `play.py` + `check.py` | implementer | sonnet | medium | reviewer | T01, T05, T08 | B |
| T18a | Participant README from my rules outline | scaffolder | haiku | low | reviewer | T08, T09 | B |
| T10a | Store: SQLite schema, writers, resume | implementer | sonnet | medium | reviewer | T00 | A |
| T10b | Scheduler: CPU slots, worker processes, container lifecycle and cleanup, fault re-queue | systems-engineer | opus | high | security-reviewer | T01, T07a, T10a | B |
| T10c | Tournament state machine + DQ/void/rerun/forfeit | implementer | sonnet | **high** | reviewer | T02–T04, T10a | B |
| T10d | Admin CLI wiring | scaffolder | haiku | low | reviewer | T10b, T10c | C |
| T13 | 15 dummy bots: baseline mixes + broken and malicious set (my spec) | bot-maker | haiku | low | reviewer | T01, T08 | B |
| T11 | Submission checker: file rules, smoke test, reports, `import`, `--allow-unchecked` | implementer | sonnet | medium | security-reviewer | T05, T07a | C |
| T12 | SSE server + wiring the frontend to live events | implementer | sonnet | medium | reviewer | T06, T10b | C |
| T17 | Anti-cheat: match rate + similarity | implementer | sonnet | medium | reviewer | T01 | C |
| T14 | Integration: `demo`, `dryrun`, `export-kit`, end-to-end wiring | implementer | sonnet | **high** | integration-reviewer | T07a, T10d, T11, T12 | D |
| T15 | Timing study tool, probe bots, `timing-report`, analysis | systems-engineer | opus | high | integration-reviewer | T07a, T10b | D |
| T21 | `setup_ubuntu.sh` + WSL clean-install verification + EC2 user-data | implementer | sonnet | medium | integration-reviewer | T14 | D |
| T16 | Execute dry run + timing study; summarise evidence | test-runner | haiku | low | orchestrator checks evidence | T13, T14, T15 | E |
| T18b | RUNBOOK + TIMING write-up from outlines | scaffolder | haiku | low | reviewer | T16, T21 | E |
| T19 | Final integration review | integration-reviewer | opus | high | — | all | F |
| T20 | Live 4-board demo with you | orchestrator + test-runner | — | — | you | T19 | F |

Parallel tasks always own disjoint files; each brief lists the files it owns and the files it must not touch. Wave A runs up to 8 tasks in parallel.

### 4.3 Orchestration loop (codified in `CLAUDE.md`, adapted from the superpowers skills)
1. **Brief.** I write `docs/briefs/Txx.md`: goal, verbatim interface contracts, owned files, files not to touch, acceptance tests, commands, report contract. It's committed on `main` first.
2. **Worktree.** `git worktree add .worktrees/Txx -b task/Txx-<slug> main`. I create it manually rather than with `isolation: worktree`, because that option branches from the default branch and I need a known BASE that already contains freshly merged dependencies. BASE is recorded in PROGRESS.
3. **Dispatch.** One line of context, the brief path ("read first"), the absolute worktree path, and the report path `docs/reports/Txx.md`. The implementer works test-first, commits on its branch and returns a status plus a one-line test summary.
4. **Review.** `git diff BASE..task/Txx` goes into a scratch file. A reviewer that didn't write the code gets the brief, report and diff paths, checks spec and quality, runs the tests read-only in the worktree, and returns a verdict with Critical/Important/Minor findings.
5. **Fix loop.** I resume the same implementer with the findings, followed by a scoped re-review. After 3 rounds I escalate one model tier. Rulings are logged in PROGRESS.
6. **Merge.** `git merge --no-ff` into `main`, then `test-runner` runs the full suite on `main`, then I remove the worktree, update PROGRESS, commit, and push at milestone end.

`PROGRESS.md` sections: current milestone; completed milestones (SHA + verification evidence); next steps; task table (status, branch, worktree, BASE, verdict); unmerged branches; open decisions; known issues; rulings log.

---

## 5. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Bot thinks on the opponent's time (early reply, background work) | Trusted supervisor SIGSTOPs the bot between turns; exact `--pids-limit`; integration test that CPU time stays frozen |
| 155U hybrid cores and 15 W throttling make compute uneven | Plugged in, "Best performance"; both bots of a game share a vCPU; T07b and T15 measure and pick N; EC2 `c7a.2xlarge` fallback |
| Docker stdio jitter causes unfair flags | Linux topology; supervisor-answered ping allowance; one process per game; reader-thread timestamps; spike in M0; README margin advice |
| Infrastructure fault scored as a bot loss | Docker exit 125/126/127, failed starts and worker crashes are aborted and re-queued (max 2, then `needs_admin`); import timer starts at `hello`; Docker Desktop Resource Saver disabled (RUNBOOK) |
| Poison game crash-loops the runner | Bounded reads; any parse error is that bot's loss; worker-crash counter → `needs_admin` |
| Run exceeds 1 hour (see §6) | Measure the real average game length after Swiss round 1; levers `swiss_rounds=3` / `ply_cap=120`, applied only with your OK; EC2 at N=7 |
| Malicious bot escapes or degrades the host | Container hardening + supervisor; Opus security review; adversarial dry-run bots (network, fork bomb, threads, memory hog, file writes, stdout flood, early-reply ponderer, protocol fuzzing) |
| Checker bypass | Module allowlist + attribute rules; container is the real boundary; a checker bypass only matters for fairness; anti-cheat; the 8 finalists' code is quick to read by eye |
| Copied or forked engine | Rule in README; similarity check against reference engines and between teams; human decision |
| Beginners' bots die on interface mistakes | Print sink; `check.py`; actionable smoke reports; README FAQ (promotion, return type, time margin); rolling checks during build hours |
| Laptop or Docker crash mid-event | Results persisted per game; deterministic resume; RUNBOOK recovery; copy `results/` to USB between phases; EC2 runs the same commands |
| SQLite on `/mnt/c` (drvfs) corrupts | Event checkout and results live on WSL ext4; startup refuses a drvfs results directory |
| No venue internet | Image pre-built and pre-pulled; offline display; the kit ships the python-chess distribution |
| Participants' Python ≠ sandbox 3.12 | README states 3.12; smoke test runs in the real image; kit tested on py3.12 and py3.14 |
| Display too heavy on the projecting laptop | Vanilla JS, CSS transforms, client-side clocks, bounded SSE queues; the server can bind to LAN for a second screen machine |
| Docker VM memory at high N (16×512 MB > 7.5 GB) | Warn above N=6 on the laptop; RUNBOOK: Docker Desktop memory 10 GB |
| Windows CRLF breaks container scripts | `.gitattributes` `eol=lf` in M0 |
| Subagent conflicts and rework | Contracts first (T00a), disjoint file ownership, waves, reviewer gates, PROGRESS ledger |
| Your other Docker images and containers | Label-scoped cleanup only, never prune; guardrails skill |
| EC2 cost | `c7a.2xlarge` ≈ $0.4–0.5/h on-demand (check current regional pricing); 2 h rehearsal + 4 h event window ≈ £2–3; stop or terminate afterwards |

---

## 6. Estimated tournament runtime (15 teams)

72 games: Swiss 4 rounds × 7 pairings × 2 = 56, plus QF 8, SF 4, Final 4, plus up to 7 Armageddons. Swiss rounds are barriers.

Waves at N=4: each Swiss round is 4 waves (4+4+4+2). The knockout is 7 (QF 2, QF Armageddon 1, SF 1, SF Armageddon 1, Final 1, Final Armageddon 1).

Per-game duration including ≈4 s overhead (start, serialised imports, calibration, teardown):
- **Fast:** instant bots, pacing floor 150×0.25 s → ≈45 s
- **Typical:** time-managed bots spend ~90% of 67.5 s and often reach the ply cap → ≈120 s
- **Worst:** both bots use their whole budget of 30 + 75×0.5 → ≈150 s

| Parallel | Waves (Swiss + KO) | Fast | Typical | Worst |
|---|---|---|---|---|
| 4 (laptop default) | 16 + 7 | ≈19 min | ≈48 min | ≈60 min |
| 3 | 20 + 11 | ≈25 min | ≈64 min | ≈80 min |
| 2 | 28 + 12 | ≈32 min | ≈82 min | ≈102 min |
| 7 (EC2 c7a.2xlarge) | 8 + 7 | ≈13 min | ≈32 min | ≈40 min |

Each row includes ≈2 min of round transitions. Worst case assumes every knockout match ties.

**Reading:** N=4 fits the hour. If the timing study forces N≤3, apply `swiss_rounds=3` (N=3 typical drops to ≈54 min) or move to EC2. Smoke tests aren't in these numbers; they run during the build hours.

---

## 7. End-to-end verification (what "done" means)
1. `python -m pytest -m "not docker"` (Windows and WSL) and `python -m pytest -m docker` (WSL) are both green on `main`.
2. `python -m arena dryrun` exits 0 with its assertion report (M9).
3. `python -m arena bench-timing --levels 4,3,2` → `docs/TIMING.md` (M10).
4. `scripts/setup_ubuntu.sh` on a clean distro → green docker suite + demo (M11).
5. **Final deliverable:** in WSL, `python -m arena demo --parallel 4` serves http://localhost:8000, opened in the Windows browser. It shows 4 sandboxed baseline games animating move by move, with names and clocks above and below each board, result banners, and the next game loading into the slot.
   - Lower the load with `--parallel 2` at launch, or `python -m arena set-parallel 2` while it runs.
   - Timing consistency: per-move referee-vs-bot timings are in `results/games/*.json`. `python -m arena timing-report` summarises the latest run, and `python -m arena bench-timing --levels 4,3,2` re-runs the full study.
