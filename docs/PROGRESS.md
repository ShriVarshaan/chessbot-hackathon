# Progress: resume from here

Last updated: 2026-12-01. A fresh session should read **this file**, then `docs/PLAN.md` (especially "Execution approach (revised 2026-12-01)" near the top), then `CLAUDE.md`, then `git log --oneline -30`. Nothing from earlier chats is needed.

## How work is done now
- Native, in one session (main model Sonnet), one milestone at a time.
- No implementation or reviewer subagents. Exceptions: one Opus subagent for the sandbox/referee security review, and Haiku subagents only for bulk mechanical work (e.g. generating test bots).
- Run the tests after each milestone, then commit and push. One final review at the end.
- Specs: the task briefs in `docs/briefs/` (where they exist) plus `docs/PROTOCOL.md` (v1.2) and `arena/models.py`. Implementation and review history for each task: `docs/reports/Txx.md`.

## Status at a glance
| Milestone | State |
|---|---|
| M0 bootstrap, contracts, topology spike | ✅ done |
| M1 harness core | ✅ done (pushed `ad1a237`) |
| M3 rules engine (Swiss, standings, knockout) | ✅ done |
| M4 starter kit | ✅ done except `export-kit` (comes with M8) |
| M5 checker/security layers | static rules ✅, module-tamper rule ✅, audit hook hardened ✅; **T11 organiser checker command not started** |
| M2 Docker sandbox | ✅ done (T07a merged `d2104eb`, T07b GO at N=4); the Opus security review is deferred to after M6, per PLAN |
| **M6 runner** (store ✅, state machine ✅, scheduler T10b ⏳, CLI T10d ⏳) | **CURRENT: next is T10b** |
| M7 display (frontend ✅, SSE server T12 ⏳) | partly done |
| M8–M13 | not started |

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

**Test status on `main` (M2 close, 2026-12-01):**
- Windows `python -m pytest -m "not docker" -q`: **733 passed, 63 skipped, 0 failed** (the skips are POSIX-only tests that run in WSL).
- WSL `-m "not docker"`: **782 passed, 1 skipped** (Playwright isn't installed in the WSL venv).
- WSL `-m docker`: **41 passed**, run green 3× in a row at the T07a merge and again after the wake-constant change.
- `docker ps -a --filter label=arena.managed=1` is empty after every run.

**Unmerged branches:** none (`task/T07a-sandbox` was merged and deleted).

## Last completed milestone: M2 (Docker sandbox)
- **T07a** was merged as `d2104eb`. The last fix-round items were: setuid/setgid bits stripped in the image (`chmod a-s`); a plain `pip install --no-cache-dir` (the BuildKit cache mount is gone); and a test allowing `/dev/mqueue`, which Docker keeps even with `--ipc=none`, while still asserting `/dev/shm` is absent. Kill/rm by the nonce-verified container ID and the confirmed-only `sweep()` were already in `d7fc910`. Full history: `docs/reports/T07a.md`.
- **T07b: GO at N=4** (`docs/spikes/T07b-timing.md`). On AC with Best performance at N=4, the overcharge beyond the bot's own work is median 1.6 ms, p99 ≤6.5 ms, max 12 ms. Overhead is median ~4 ms. Slot spread is 1.14–1.17× (CV 5–6 %), and N=4 runs no slower than N=1. On battery, compute takes ~1.9× longer, so the RUNBOOK must require AC with "Best performance". Pace must stay ≥0.25 s.
- `GameConfig.wake_allowance = 0.0005` makes allowance = `min(cap, median ping + wake)`. This is PROTOCOL v1.3, with `[time] wake_allowance` in `arena.toml`. A harness change means rebuilding the image (`python -m arena.sandbox.build` in WSL); `ensure_image()` refuses or rebuilds a stale one.
- `arena/bench_timing.py` (`python -m arena.bench_timing --levels 1,4`, WSL only) is the seed for T15 (M10). It writes JSON to `results/bench/`.

## Next milestones (in order)
1. **M6 runner (CURRENT):** T10b scheduler (`docs/briefs/T10b.md`; uses `DockerTransport`/`CpuSlots`/`sweep`/`ensure_image` from T07a; **must check `transport.removed` before `CpuSlots.release`**; only the main process writes to the store), then T10d admin CLI (no brief yet: argparse wiring for `start`/`status`/`pause [--now]`/`resume`/`set-parallel`/`rerun [--force]`/`dq [--void]`/`import`/`check`/`export`, through the store's commands table).
2. **M5 rest:** T11 organiser checker `arena import`/`arena check` (`docs/briefs/T11.md`).
3. **M7:** T12 SSE server (`docs/briefs/T12.md`). It also hardens the two flaky Playwright tests.
4. **M8:** T14 integration: `python -m arena demo --parallel 4`, `dryrun`, `export-kit` (no brief yet; see PLAN §3/§7).
5. **M9** dry run with the 15 dummy bots (manifest in `tests/dummy_bots/manifest.json`; contained bots are asserted by side effects); **M10** timing study T15 (`bench-timing --levels 4,3,2`, `timing-report`); **M11** Linux/EC2 setup T21; **M12** anti-cheat T17 (Stockfish match rate + code similarity); **M13** RUNBOOK + TIMING docs, final review, live 4-board demo.
6. **Security review (the one allowed Opus subagent):** after M2 and M6, review the T07a fix-round completion and the scheduler's container lifecycle and cleanup.

## Open decisions
- None blocking. Approved deviations are already recorded: the memory-aware parallel clamp; supervisor as PID 1 with `--pids-limit=2` and no `--init`; `--ipc=none`; container boot excluded from the startup budget.

## Known issues
- **The audit hook is a tripwire, not a boundary.** A bot that beats the static checker can reach any stdlib module via the import machinery and run native code in-process; only the container confines it. Documented in `starter_kit/harness/runner.py`'s header and in `docs/reports/T01b.md`.
- **Flaky Playwright tests under heavy load:** `tests/frontend/test_display.py::test_en_passant_and_promotion` and `::test_reconnect_badge_and_recovery`. They pass on re-run; T12 is to harden them.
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
