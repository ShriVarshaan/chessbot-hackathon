# Progress: resume from here

Last updated: 2026-12-01. A fresh session should read **this file**, then `docs/PLAN.md` (especially "Execution approach (revised 2026-12-01)" near the top), then `CLAUDE.md`, then `git log --oneline -30`. Nothing from earlier chats is needed.

## How work is done now
- Native, in one session, one milestone at a time.
- No implementation or reviewer subagents. Exceptions: one Opus subagent for the sandbox/referee security review, and Haiku subagents only for bulk mechanical work (e.g. generating test bots).
- Run the tests after each milestone, then commit and push. One final review at the end.
- Specs: the task briefs in `docs/briefs/` (where they exist) plus `docs/PROTOCOL.md` (v1.3) and `arena/models.py`. Implementation and review history for each task: `docs/reports/Txx.md`.

## Status at a glance
| Milestone | State |
|---|---|
| M0 bootstrap, contracts, topology spike | ✅ done |
| M1 harness core | ✅ done (pushed `ad1a237`) |
| M3 rules engine (Swiss, standings, knockout) | ✅ done |
| M4 starter kit | ✅ done except `export-kit` (comes with M8) |
| M5 checker/security layers | ✅ done (T11 organiser checker `arena import`/`arena check`) |
| M2 Docker sandbox | ✅ done (T07a merged `d2104eb`, T07b GO at N=4) |
| M6 runner (store, state machine, scheduler T10b, CLI T10d) | ✅ done (`6a267bb`, `a244389`, `8bb2643`) |
| Security review (Opus) of M2 + M6 | ✅ done: With fixes → all fixed (`5696873`); record `docs/reports/security-M2-M6.md` |
| M5 rest: T11 organiser checker | ✅ done |
| M7 display (frontend + SSE server T12) | ✅ done |
| M8 integration + demo (T14) | ✅ done (sandboxed 4-board demo verified in WSL; `docs/img/demo-*.png`) |
| M9 dry run | ✅ PASSED sandboxed, 13.5 min (`docs/reports/M9-dryrun.md`) |
| M10 timing study | ✅ N=4 recommended; p99 overcharge 9.3 ms (`docs/TIMING.md`) |
| M11 Linux/EC2 setup | ✅ `scripts/setup_ubuntu.sh`, `scripts/ec2-user-data.sh` (run on the existing WSL distro; a clean-distro and EC2 rehearsal are the owner's steps) |
| M12 anti-cheat | ✅ `arena/anticheat.py` (unit-verified; no Stockfish on this machine, engine part tested with a fake engine) |
| M13 docs + final review | ✅ RUNBOOK, TIMING, README; final security review With fixes → all fixed (`docs/reports/security-M13.md`). **Remaining owner steps:** live demo with you, then tag `v1.0-event`; optional EC2 rehearsal |

## Merged to `main` (all tests passing)
| Task | What | Merge commit |
|---|---|---|
| T00a–c | agents, CLAUDE.md, contracts, scaffolding, latency spike (`docs/spikes/T00c-latency.md`) | `8a84d0e`, `ef19016` |
| T01 | harness: protocol, runner, supervisor (PID 1), clock, game loop, SubprocessTransport, openings | `5c2fe22` |
| T01b | runtime audit hook hardening (a tripwire; the container is the boundary) | `d5dc65e` |
| T02 | Swiss pairing + bye (`arena/swiss.py`) | `e8ecd86` |
| T03 | standings + tiebreaks (`arena/standings.py`) | `8973ddf` |
| T04 | knockout + Armageddon (`arena/knockout.py`) | `e73b2d7` |
| T05 | static submission rules (`starter_kit/harness/rules.py`, 193-sample corpus) | `83330f3` |
| T05b | `MODULE_ATTR_WRITE` rule (corpus now 220) | `b33dd13` |
| T06 | live display frontend (`arena/web/`, mock feed, Playwright tests) | `67195a0` |
| T08 | bot template + random/greedy/minimax baselines | `b911bed` |
| T09 | participant `play.py` + `check.py` | `d76de37` |
| T10a | SQLite store (`arena/store.py`) | `75cee9c` |
| T10c | tournament state machine (`arena/tournament.py`) | `9d57643` |
| T13 | 15 dry-run dummy bots + manifest (`tests/dummy_bots/`) | `9fcb252` |
| T07a | Docker sandbox: Dockerfile, `build.py`/`ensure_image`, `DockerTransport`, `sweep`, `CpuSlots`/`clamp_parallel`, containment tests; security fix round complete | `d2104eb` |
| T07b | SIGCONT wake constant (`GameConfig.wake_allowance` 0.5 ms, PROTOCOL 1.3); `arena/bench_timing.py` + timer bot; record `docs/spikes/T07b-timing.md` | `807a506` + docs |
| T18a | participant README (`starter_kit/README.md`) | `180d238` |
| T10b | scheduler (`arena/scheduler.py`) + game worker (`arena/worker.py`); `Store.unclaim`; game-scoped `sweep(game_id=)` | `6a267bb` |
| T11 | organiser checker (`arena/checker.py`): zip-safe import, snapshots (0444/0555, no symlinks followed), 2 sandboxed smoke games, paste-ready reports; CLI `import`/`check` | see git log |
| T12 | SSE display server (`arena/server.py`, mirror state, bounded per-client queues, snapshot on resume/layout); `start` serves it (`--host/--port/--no-display`); scheduler `game_start.fen` = start position (PROTOCOL §5 clarified); 2 flaky Playwright tests hardened (5/5 under 4 CPU burners) | see git log |
| T14 | `demo` (8 baselines, `results-demo/`), `dryrun` (`arena/dryrun.py`), `export-kit` (`arena/kit.py`, vendored chess wheel; verified offline in a fresh py3.12 venv) | see git log |
| T10d | admin CLI (`arena/cli.py`, `python -m arena`), `arena/config.py`; M6 kill-and-resume test | `a244389`, `8bb2643` |

**Test status on `main` (2026-12-01, after the M13 fixes):**
- Windows `-m "not docker"`: **839 passed, 67 skipped**.
- WSL `-m "not docker"`: **891 passed, 2 skipped**; WSL `-m docker`: **46 passed, 2 skipped**; 0 leftover containers.
- Full sandboxed dry run: PASSED (`docs/reports/M9-dryrun.md`); unsandboxed small dry run re-passed after the fixes.
- Run the suites **one at a time**: running them back to back in one command once ran the laptop out of memory (Docker Desktop's VM holds ~8 GB).
- `docker ps -a --filter label=arena.managed=1` is empty after every run.

**Unmerged branches:** none locally. `origin/task/T07a-sandbox` still exists on GitHub (already merged); delete it only if the owner asks.

## Security review of M2 + M6 (done)
`docs/reports/security-M2-M6.md` holds the full table. The verdict was With fixes: no Critical findings and no bot-exploitable containment break. All 4 Important findings and the Minors were fixed in `5696873`:
- **runner lock:** `arena/runlock.py`, `<results>/runner.lock`; a second `start` or `--fresh` on a live dir is refused
- **one queue per worker**, discarded after a kill
- **container names carry the nonce:** a replay never collides with a leftover
- **CPU quarantine:** after any non-clean end the CPU is quarantined until a game-scoped sweep ≥10 s (`settle`) later is clean, retried every 5 s; shutdown waits 2 s and then sweeps the run
- **`sweep()`** raises if anything is left under the filter
- **workers:** they exit when the runner dies (parent watcher) and ignore SIGINT; the runner also handles SIGHUP
- **per-game watchdog**
- **record errors** requeue the game and pause the tournament
- **untrusted text:** one-line console output, a CSV formula guard, team names printable and ≤40 characters
- **image:** the runner uses `arena-bot:<hash>`

Open: docker calls in the main loop are still synchronous (M4, partly addressed). For T11: normalise snapshot modes (`a+rX`) and never follow symlinks when importing.

## Last completed milestone: M6 (tournament runner)
- **T10b scheduler** (`arena/scheduler.py`, `arena/worker.py`), following `docs/briefs/T10b.md`:
  - a single-threaded main loop: commands → reap workers → `advance()` → start games → status
  - one `spawn` worker process per game on CPU slot `1 + i`; workers never touch the store (they send events and the outcome over a queue)
  - aborted → `mark_aborted` (retry, then `needs_admin`, which pauses the tournament with a message); a worker that dies silently = aborted ("worker crashed")
  - a `TournamentError` (unpairable) pauses with the message in a `status` event
  - a CPU is released only after the worker exits and its containers are confirmed gone; otherwise a game-scoped `sweep`, and if that fails the CPU is quarantined and the sweep retried each tick
  - PROTOCOL §5 events plus `snapshot()` for T12
  - audit events in the store: `runner_start`, `game_started` (cpu, parallel, running), `slot_released`
- **Rulings (T10b):**
  - `pause_now` and shutdown use the new `Store.unclaim` (running → queued, **no retry spent**)
  - worker `game_end` events are dropped; the scheduler emits `game_end` only after the result is durable (aborted games show `aborted, will be replayed`)
  - lowering N lets surplus slots drain; a new game always takes the lowest free CPU within `1..N`
  - a team with no snapshot → aborted, then needs_admin with a message
- **T10d CLI** (`arena/cli.py`; no brief existed, scoped from PLAN §2.7):
  - commands: `start [--parallel N] [--fresh]`, `status [--json]`, `pause [--now]`, `resume`, `set-parallel N`, `rerun GAME [--force]`, `dq TEAM --reason R [--void]`, `export [--out]`
  - admin commands are written to the store's commands table and wait up to `--wait` (3 s) for the runner's answer; if the runner is down they stay queued and apply when it starts
  - `--fresh` = start over keeping the teams; the old DB/PGNs/JSON move to `<results>/old-<time>/`, and nothing is deleted
  - hidden `--unsafe-no-sandbox` runs bots as plain processes (dev and tests only; prints a warning)
  - `import`/`check` come with T11; `demo`/`dryrun`/`export-kit` with T14
  - `arena/config.py` loads and validates `arena.toml`
- **M6 verification** (`tests/integration/test_m6_runner.py`, 15 deterministic bots):
  - a hard kill of the runner process mid-round 2 then a restart gives **exactly** the uninterrupted run's games, standings and champion
  - live `set-parallel` 4→2→6
  - no start above N, and no CPU double-booked, checked from the audit events
- **Scheduler unit tests:** full run, resume, parallel changes, pause/resume/pause_now, injected infra fault → needs_admin, killed worker, DQ forfeit, unpairable round, rerun, dq --void, bad commands, a broken sink, quarantine.
- **Docker integration** (`tests/integration/test_scheduler_docker.py`): 4 teams on 2 slots with real containers, CPUs {1,2}, nothing left behind.

## Previously: M2 (Docker sandbox)
- **T07a** was merged as `d2104eb`. Fix-round completion: setuid/setgid bits stripped, a plain `pip install --no-cache-dir`, and a test allowing `/dev/mqueue` while asserting `/dev/shm` is absent. Full history: `docs/reports/T07a.md`.
- **T07b: GO at N=4** (`docs/spikes/T07b-timing.md`). On AC with Best performance at N=4, the overcharge beyond the bot's own work is median 1.6 ms, p99 ≤6.5 ms, max 12 ms. Slot spread is 1.14–1.17×. On battery, compute takes ~1.9× longer, so the RUNBOOK must require AC with "Best performance". Pace must stay ≥0.25 s.
- `GameConfig.wake_allowance = 0.0005` (PROTOCOL v1.3). A harness change means rebuilding the image (`python -m arena.sandbox.build` in WSL); `ensure_image()` refuses or rebuilds a stale one.
- `arena/bench_timing.py` is the seed for T15 (M10).

## Next milestones (in order)
1. **Starter repo for participants:** `C:/Users/varsh/Documents/chessbot-starter` is a separate local git repo with the kit's contents (the same files as `dist/starter_kit.zip`, plus `.gitignore`/`.gitattributes`). Remote: https://github.com/ShriVarshaan/chessbot-starter-repo (pushed 2026-12-01; a fresh clone from GitHub passes `check.py`). After any change to `starter_kit/`, run `python -m arena export-kit`, unzip it over that folder, and commit there.
1. **Project complete.** Owner steps: run `python -m arena demo --parallel 4` in WSL and look at http://localhost:8000 together; then `git tag v1.0-event && git push origin v1.0-event`. Optional: EC2 rehearsal (RUNBOOK §8), a fresh `bench-timing` on the event day, and Stockfish plus reference engines for `anticheat`.

## Open decisions
- None blocking. Approved deviations are already recorded: the memory-aware parallel clamp; supervisor as PID 1 with `--pids-limit=2` and no `--init`; `--ipc=none`; container boot excluded from the startup budget.

## Known issues
- **The audit hook is a tripwire, not a boundary.** A bot that beats the static checker can reach any stdlib module via the import machinery and run native code in-process; only the container confines it. Documented in `starter_kit/harness/runner.py`'s header and in `docs/reports/T01b.md`.
- **The WSL `test_scaffold` gitignore test fails inside git worktrees** (Linux git can't read a Windows-path `.git` pointer). It passes in a normal checkout. Worktrees are no longer used.
- The python-chess 1.11.2 import emits a DeprecationWarning under Python 3.14. This is upstream and harmless; the sandbox uses 3.12.
- Old `arena-bot:<hash>` image tags accumulate after each harness change. They're harmless; never prune, remove by tag if needed.
- Windows' power-mode overlay (Best performance) isn't readable from the registry on this build; check it by eye before timing runs.
- The participant README says "10 fixed openings", while `play.py --opening` also accepts 0 (the start position).

## Environment facts
- Laptop: Intel Core Ultra 7 155U (2P+8E+2LP, 14 threads), 15.5 GB RAM, Docker Desktop 28.3 (14 vCPUs, ~8 GB VM).
- **Event topology: the referee runs in the WSL Ubuntu 24.04 distro** (`wsl -d Ubuntu`; Python 3.12.3; Docker CLI 29.1). The venv `~/arena-venv` has chess 1.11.2 and pytest.
- Docker tests: `wsl.exe -d Ubuntu -- bash -lc "cd /mnt/c/Users/varsh/Documents/chessbot-hackathon && ~/arena-venv/bin/python -m pytest -m docker -q -p no:cacheprovider"`
- Windows host: Python 3.14.2 with pytest, chess and Playwright/Chromium; `py -3.12` exists (no chess).
- **Docker safety:** everything is labelled `arena.managed=1`, and cleanup is by label only. Never prune; the machine has the owner's other images and containers.
- `gh` CLI isn't installed. Remote: `origin` → github.com/ShriVarshaan/chessbot-hackathon.

## Key rulings (full log in the `docs/reports/*.md` files)
- PROTOCOL v1.2: pre-write `t_send`; paced ping calibration (pings answered by the supervisor); `go` written before SIGCONT; single-threaded supervisor; names and title in the display events.
- Rules (PLAN §0): folder submissions; bye = 1; Armageddon has the higher seed as Black (W 30 s / B 20 s); pace 0.25 s; own code required (AI-generated allowed; copying existing bots banned); automatic draws with no claims.
- Only the main runner process writes results to the store (`record_result`); game workers send outcomes over a queue.
- InfraError (→ abort and replay) only when a container never started. Anything bot-caused is a loss.
