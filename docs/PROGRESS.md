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
| **M2 Docker sandbox** | **CURRENT: T07a partially done on branch `task/T07a-sandbox`; T07b not started** |
| M6 runner (store ✅, state machine ✅, scheduler T10b ⏳, CLI T10d ⏳) | partly done |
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
| T18a | participant README (`starter_kit/README.md`) | `180d238` |

**Test status on `main` (`e38702f`):** Windows `python -m pytest -m "not docker" -q` gives **688 passed, 53 skipped, 0 failed**. The skips are POSIX-only tests that run in WSL; the last WSL runs were green apart from the worktree-only scaffold issue below. No failing tests on `main`.

## CURRENT milestone: M2 (Docker sandbox)
### T07a: branch `task/T07a-sandbox`, head `d7fc910` (NOT merged; no worktree; `git switch task/T07a-sandbox` to continue)
Spec: `docs/briefs/T07a.md` (including the binding hand-off notes at the end). Full history and the security review: `docs/reports/T07a.md`.

**Done and committed on the branch:**
- `arena/sandbox/Dockerfile`, `build.py` (`python -m arena.sandbox.build` → `arena-bot:<hash>` + `arena-bot:1`)
- `docker_transport.py` (`DockerTransport`, `sweep`, `container_name`)
- `cpus.py` (`CpuSlots`, `clamp_parallel`, `available_cpus`)
- containment tests `tests/integration/test_sandbox.py` with `tests/integration/sandbox_bots/`
- `tests/unit/test_cpus.py`
- the merge of `main` (T01b) into the branch
- **security review (Opus): no Critical findings; the container held against every attack tried**

**Fix round from that review: partially done (commit `d7fc910`):**
- ✅ snapshot walk uses `os.lstat` (symlinks can't cause an abort or exception)
- ✅ ping-before-`hello` infra check (`infra_start_timeout`), so container boot no longer counts against the bot's 10 s import budget
- ✅ memory-aware `clamp_parallel` (+ `available_memory()`; reserve 1.5 GiB; ≈6 games on this laptop). This is an approved deviation from PLAN's CPU-only formula.
- ✅ image label `arena.harness=<content_hash>` + `ensure_image()` (rebuilds when the harness changes)
- ✅ `--ipc=none` (removes the writable 64 MB `/dev/shm`)
- ✅ a raw-runner canary probe (proves containment tests bypass the audit hook); fixture bot `exit3_import`
- ✅ scoped `sweep()` in the tests, plus a fake-docker argv test
- ❌ **left to do:**
  1. `chmod a-s` the setuid/setgid binaries in `arena/sandbox/Dockerfile` (a test already expects it)
  2. resolve the `/dev/mqueue` test expectation: Docker keeps `/dev/mqueue` mounted even with `--ipc=none` (the reviewer confirmed it; a POSIX queue via `open()` gives EINVAL). **Fix the test** to allow `/dev/mqueue`, and still assert `/dev/shm` is absent.
  3. `kill()` and `rm -f` act on the nonce-verified **container ID**, not the name (`--cidfile` or resolve-then-verify)
  4. `sweep()` returns only removals it confirmed, or raises InfraError if the confirming `docker ps` fails
  5. Dockerfile pip line: drop `--no-cache-dir` or the BuildKit pip cache mount (they conflict)
  6. rebuild the image (`python -m arena.sandbox.build` in WSL), run the docker suite **3×** green, the Windows fast suite green, `docker ps -a --filter label=arena.managed=1` empty
  7. merge `task/T07a-sandbox` into `main`

**Failing tests on the branch (WSL docker suite: 39 passed, 2 failed):**
- `tests/integration/test_sandbox.py::test_image_harness_is_root_owned_read_only_and_has_no_compilers`: `p["id.setuid"]` isn't empty (needs item 1)
- `tests/integration/test_sandbox.py::test_only_bot_is_mounted_from_the_host`: asserts `/dev/mqueue` is absent (needs item 2)

Non-docker tests on the branch: 42 passed, 10 skipped.

### T07b: not started (mini timing check at N=4, a go/no-go on topology)
No brief file yet. Scope (PLAN §3 M2):
- run 4 parallel games through `DockerTransport` and report the referee-vs-bot overhead distribution
- **run on AC power with Windows "Best performance"**, re-measuring the CPU-speed spread (T00c ran on battery)
- **add the SIGCONT wake constant to the allowance:** T07a measured go-minus-ping at 0.46 ms with 1 game and 0.55 ms with 4, both ≥0.3 ms. Add a fixed constant (~0.5 ms) to the allowance in `harness/game.py`.
- record that pace must stay ≥0.25 s: kernel work a SIGSTOP can't interrupt can otherwise inflate the opponent's time (T07a review, minor 5)

**M2 is complete when:** T07a is merged, T07b's numbers are recorded in `docs/spikes/` or `docs/TIMING.md`, and the docker suite is green in WSL. Then push.

## Next milestones (in order)
1. **M6 runner:** T10b scheduler (`docs/briefs/T10b.md`; uses `DockerTransport`/`CpuSlots`/`sweep`/`ensure_image` from T07a; **must check `transport.removed` before `CpuSlots.release`**; only the main process writes to the store), then T10d admin CLI (no brief yet: argparse wiring for `start`/`status`/`pause [--now]`/`resume`/`set-parallel`/`rerun [--force]`/`dq [--void]`/`import`/`check`/`export`, through the store's commands table).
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
