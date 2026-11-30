# Progress

Last updated: 2026-11-29. Read this file, then `docs/PLAN.md`, then `git log`.

## Current milestone
**Wave B (M2 sandbox, M4 kit, M5 security layers) in progress.** M1 complete and pushed (`ad1a237`).

Merged in wave B so far:
- T05b `MODULE_ATTR_WRITE` rule (`b33dd13`)
- T09 `play.py`/`check.py` (`d76de37`)
- T13 dummy bots (`9fcb252`)

Running (all resumed 2026-11-30 after a usage-limit stop):

| Task | Branch | State |
|---|---|---|
| T07a sandbox | `task/T07a-sandbox` | CPU slots committed (`d483781`); Dockerfile, transport and tests uncommitted |
| T01b hook hardening | `task/T01b-hook-hardening` | `dbfdd03` committed; attack verification in progress |
| T18a README | `task/T18a-readme` | not started yet |

Briefs ready, not dispatched: T10b scheduler (needs T07a merged).
Briefs still to write: T10d CLI, T11 checker command, T12 SSE server, T14 integration, T15 timing study, T17 anti-cheat, T21 Linux setup.

## Completed
| Step | Commit | Evidence |
|---|---|---|
| Step 1: 10 project-scoped skills vendored into `.claude/skills/` (provenance in `SOURCES.md`) | `16cb62d` | Pushed; Claude Code lists all 10 skills |
| Plan approved and saved as `docs/PLAN.md` | `c52d65a` | Approved by the organiser 2026-11-29 |
| T00a: 9 agents, `CLAUDE.md`, `arena/models.py`, `docs/PROTOCOL.md`, T00b/T00c briefs | `07dae45` | — |
| T00b: scaffolding (`.gitignore`, `.gitattributes`, `pyproject`, `arena.toml`, skeleton, scaffold tests) | `5d2b287`, merged in `8a84d0e` | reviewer: spec PASS, ready to merge (3 minor cosmetic notes); 4/4 tests on `main` |
| T00c: topology and latency spike | (this commit) `docs/spikes/T00c-latency.md` | Orchestrator reviewed the raw tables; topology B accepted |
| **M0 verified** | (this commit) | `pytest -m "not docker"` 4 passed; `check-ignore` matches results/, submissions/, .worktrees/, *.pgn, *.db; 9 agents loaded; 0 leftover `arena.managed` containers; spike recorded |

## Key T00c numbers (on battery, Balanced plan)
- WSL topology: 4 concurrent games, per-move round trip 1.6 ms median / 3–4 ms p99 / 8–10 ms max (paced: 3.0 / 6.4 / 11). The Windows host is 1.5–2× worse at the median and 2–4× worse in the tail.
- SIGSTOP freeze is exact (0 ns of child CPU), and a pair costs ~0.07 ms. `--pids-limit=3` works and blocks fork, threads and subprocess. `--log-driver=none` works with `-i`.
- Container start ~0.5–0.6 s; whole lifecycle ~0.75–0.9 s. Paced ping calibration adds ~2.5 s per game (runtime estimate +~1 min at N=4).
- Single-core speed drops ~30 % at N=4 and ~70 % at N=8 (on battery).

## Next steps
1. As each wave A task reports: save its report to `docs/reports/Txx.md`, build the diff package, dispatch its reviewer, run the fix loop, then merge. M1 itself = T01 merged and verified; T02–T04 make up M3; T05 is part of M5; T06 is part of M7; T08 is part of M4.
2. Owed by the orchestrator before wave B: the T13 malicious-bot spec.
3. **Before T07b picks N, re-run the CPU-speed and paced measurements on AC power in "Best performance" mode** (T00c ran on battery).

## Task status
| ID | Status | Merge | Review |
|---|---|---|---|
| T02 Swiss | merged | `e8ecd86` | ready (round 0) |
| T03 standings | merged | `8973ddf` | ready (round 0) |
| T04 knockout | merged | `e73b2d7` | 1 fix round |
| T05 static rules | merged | `83330f3` | 3 security fix rounds; residual risk moved to the runtime audit hook |
| T06 display | merged | `67195a0` | 1 fix round |
| T08 baselines | merged | `b911bed` | ready (round 0) |
| T10a store | merged | `75cee9c` | 2 fix rounds |
| T10c tournament | merged | `9d57643` | 1 fix round |
| T01 harness | merged | `5c2fe22` | 2 security reviews; audit hook = tripwire until T01b |
| T13 dummy bots | merged | `9fcb252` | 1 fix round |
| T07a sandbox | brief ready (`docs/briefs/T07a.md`, with T01 hand-off notes) | waits for T01 | — |
| T09 kit tools | brief ready | waits for T01 | — |
| T10b scheduler, T10d CLI, T11 checker, T12 server, T13 dummy bots, T18a README | briefs not yet written | — | — |

**Resuming:** `git -C .worktrees/T01 log aa491a6..HEAD` and `git status`. The fix-round items are listed in `docs/reports/T01.md` (security review section) and in the orchestrator message summarised there: items 1–6 plus the audit hook (item 7).

## Unmerged branches
- (wave B branches, listed in the task table as they're created)

## Open decisions
None. Topology is decided: WSL Ubuntu (B).

## Known issues
- **Flaky Playwright tests under load** (`tests/frontend/test_display.py`): `test_en_passant_and_promotion` and `test_reconnect_badge_and_recovery` occasionally time out when the full suite runs alongside other heavy jobs; they pass on re-run. To be hardened in T12, which touches the frontend tests anyway.
- **The WSL `test_scaffold` gitignore test fails inside worktrees** (Linux git can't read a Windows-path `.git` pointer). Environment only; it passes on Windows and in a normal checkout.
- The python-chess 1.11.2 import emits a DeprecationWarning under Python 3.14 (`asyncio.DefaultEventLoopPolicy`). This is upstream and harmless; the sandbox uses 3.12.
- PROTOCOL v1.2 (2026-11-29): the display events carry team names and the title.
- The usage limit can interrupt long waves. Keep this file current so work can resume.
- Project agents created mid-session loaded after a short delay. They're dispatchable by name now (`subagent_type: implementer`, etc.). Until they loaded, `general-purpose` with a role-file pointer was used (T00b, T00c).
- Subagents can't write report files directly (the harness blocks writes it classifies as a "report"). Rule from now on: implementers return their report text in their final message, and the orchestrator saves it to `docs/reports/Txx.md`. Same for the reviewer verdicts worth keeping.
- The T00c raw data is in session scratch, which isn't durable. The summary is in `docs/spikes/T00c-latency.md`.
- The BuildKit cache holds an unlabelled pip layer from the spike. Harmless; it isn't pruned (no unscoped prunes, by rule).

## Environment facts
- Laptop: Intel Core Ultra 7 155U (2P+8E+2LP, 14 threads), 15.5 GB RAM, Docker Desktop 28.3 (14 vCPUs, ~7.5 GB).
- WSL distro `Ubuntu` 24.04.4: Python 3.12.3, Docker CLI 29.1.3; no pytest or chess yet. Host: Python 3.14.2 with pytest 9.1.1 and chess installed (T00b); `py -3.12` is available (no pytest).
- `gh` CLI is not installed. Remote: `origin` → github.com/ShriVarshaan/chessbot-hackathon.

## Rulings log
- 2026-11-29: the referee runs in WSL Ubuntu (topology B), confirmed by T00c. The Windows host stays as a development fallback.
- 2026-11-29: worktrees are created manually from local `main`, not with `isolation: worktree`.
- 2026-11-29: the T00c spike counts as measurement, so its review is the orchestrator checking the raw numbers.
- 2026-11-29: T00b's commit carries a Haiku co-author trailer instead of Opus. Accepted, since it's more accurate about who wrote it.
- 2026-11-29: PROTOCOL bumped to v1.1 with T00c R1–R5 (pre-write `t_send`, paced ping calibration, `go` written before SIGCONT, single-threaded supervisor, per-container reader and drain threads with `--log-driver=none`). Cost if wrong: re-tuning in T07b.
