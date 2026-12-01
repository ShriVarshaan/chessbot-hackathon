# Security review: M2 sandbox completion + M6 runner (2026-12-01)

Reviewer: `security-reviewer` (Opus), the one Opus subagent allowed by PLAN "Execution approach". It reviewed `main` at `ff8820f` read-only and ran its experiments in WSL, leaving no `arena.managed` containers or stray processes behind. The fixes were made natively in the main session.

**Verdict: With fixes.** No Critical findings and no bot-exploitable containment break. Every T07a fix-round item is done. There were four Important lifecycle and cleanup bugs (all reproduced) and eight Minor ones.

## T07a fix-round checklist (verified by the reviewer)
All done: setuid/setgid bits stripped (`find / -perm /6000` finds nothing); kill/rm by the nonce-verified ID; `--ipc=none`; lstat snapshot walk; ping-before-hello infra check; `ensure_image` staleness; memory-aware `clamp_parallel`; the pip flag; the scoped test sweep; the read-only mount asserts; the raw-runner canary. `sweep()` was missing one case (it didn't raise on a partial `rm` failure); fixed as I4.

## Findings and resolutions
| # | Finding (reviewer) | Resolution |
|---|---|---|
| I1 | A second `start` on the same results dir requeued and swept the first runner's live games, which were then scored as crashes; CPUs were double-booked and both runners declared a champion | `arena/runlock.py`: `start` holds an exclusive, non-blocking OS lock on `<results>/runner.lock` (`flock`, or `msvcrt` on Windows) for its whole run, and `--fresh` only happens inside the lock. A second start fails with "a runner is already running (pid N)". Test: `test_a_second_start_on_a_live_results_dir_is_refused` |
| I2 | One shared `multiprocessing.Queue`: terminating a worker mid-write (an outcome over 64 KB, i.e. any bot with ~64 KB of stderr) left `_wlock` held and a partial message in the pipe. Every other worker stalled, the main loop blocked in `get_nowait`, and only `kill -9` stopped the runner | Each worker gets its **own queue**. `_kill_worker` and `_finish` throw the channel away (`cancel_join_thread` + `close`), and `_reap` treats a broken channel as "check liveness". Test: `test_a_killed_worker_does_not_wedge_the_other_games` |
| I3 | Killing a worker while its `docker run` was in flight: the container appeared after the sweep, and the replay's `docker run --name` then conflicted until the game reached needs_admin. The CPU was also reused while the leftover booted | (a) Container names end with the nonce's first 8 hex digits, so a replay never collides. (b) After any non-clean end (aborted, crashed or killed worker, watchdog, pause_now, DQ, shutdown) the CPU is **quarantined**: it is released only by a game-scoped sweep run ≥ `settle` (10 s) after the stop, retried every 5 s while Docker fails. (c) `shutdown()` waits 2 s, then sweeps the whole run. Tests: docker `test_pause_now_during_container_boot_never_blocks_the_replay` (3 kills during boot; replay clean, 0 retries spent, nothing left), the unit tests on settle and retry timing, and `test_leftover_of_an_earlier_attempt_never_blocks_a_replay_and_is_left_alone` (replaces the old name-conflict test) |
| I4 | `sweep()` ignored a failed `rm -f` and reported clean while the container still existed, so the CPU was released | `sweep()` raises InfraError if the confirming `ps` lists **anything** under the filter (failed removals or containers that appeared meanwhile), including `rm`'s stderr. Fake-docker tests for both cases |
| M1 | Orphaned workers kept playing (then hung) after `kill -9` of the runner | A worker thread watches `multiprocessing.parent_process()`. When the parent dies, it `kill()`s both transports and `os._exit`s. `--fresh` sweeps the replaced run's containers. POSIX test: `test_workers_stop_soon_after_the_runner_is_hard_killed` |
| M2 | Ctrl+C hit the workers too (a possible retry spent); SIGHUP was ignored | Workers ignore SIGINT (the runner decides); the runner handles SIGHUP like SIGTERM. The `docker info` traceback on Ctrl+C during startup is cosmetic and left alone |
| M3 | No per-game watchdog | Wall-clock bound per game: boot + imports + pings + both full clocks + ply × (inc + pace) + 60 s. Past it, the worker is stopped and the game aborted ("watchdog"). Test: `test_watchdog_aborts_a_game_that_never_ends` |
| M4 | Synchronous docker calls in the main loop, every tick, during an outage | Partly addressed: quarantine sweeps run only when due (after the settle time, then every 5 s), not every tick. Each call is still synchronous (≤ 30 s). Game clocks are in the workers and unaffected. Accepted for now |
| M5 | A `record_error` left the game `running` with no worker | The game is unclaimed back to the queue and the tournament pauses with the message. (A DQ racing an in-flight outcome is still just logged: the game is already DONE by forfeit.) Test: `test_record_error_puts_the_game_back_and_pauses` |
| M6 | Untrusted text on the organiser's console and in CSV | `console_sink` prints names, detail and messages as one printable line (`one_line`). `export` CSVs prefix cells starting with `= + - @ TAB CR` with `'`. `Tournament.register` rejects names that are not printable or longer than 40 characters |
| M7 | Runner used the mutable `arena-bot:1` tag | `start` runs `arena-bot:<content-hash>` after `ensure_image`, and refuses if that tag is missing |
| M8 | The bystander test container had no `--rm` | Added `--rm` |

## Notes carried to T11 (organiser checker / import)
- Normalise snapshot modes on import (`chmod -R a+rX`). A non-world-readable file gives InfraError on every game, then needs_admin, and the tournament pauses.
- The import copy must not follow symlinks (`copytree(symlinks=True)` or reject them). Otherwise a submission could pull host files into its snapshot.

## What held (reviewer)
- No bot-triggered abort or replay path: InfraError comes only from `start()`, before any bot code exists.
- `validate_reply` checks the type of every field.
- Bot stdout and stderr are bounded.
- `detail` goes through `clean_bot_text`; PGN headers are escaped.
- Stale-token messages are dropped; `record_result` re-checks not-DONE; the single-writer rule holds.
- Every removal is `rm -f` by an ID taken from a label filter or the nonce. There is no prune anywhere.
- Ctrl+C in steady state left nothing behind, with no retries spent.
