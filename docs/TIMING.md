# Timing study (M10, T15), 2026-12-01

**Verdict:** run the event at **N=4** on the laptop. Every level met the targets, with room to spare:
- the referee's p99 overcharge per move is 9.3 ms at N=4, against a target of < 20 ms
- slot CPU spread is 1.04×

Re-run before the event with `python -m arena bench-timing --levels 4,3,2`, then `python -m arena timing-report --md docs/TIMING.md`.

## Method
**Topology.** The referee runs in WSL Ubuntu 24.04, with real `DockerTransport` containers and the full sandbox flags. Each game runs in its own OS process, with both containers of game *k* pinned to vCPU *k*; vCPU 0 is left to the host.

**Load.** Pace 0.25 s, ply cap 120, 120 s clocks (so nobody flags), and 3 games per slot per level, measured at N = 4, 3 and 2.

**Probe.** Both sides run the timer bot (`arena/bench_bots/timer`). Each move it does a fixed pure-Python loop of 150k iterations, then picks a random legal move. It reports its own `get_move` time on stderr.

**Metrics:**
- **overhead** = referee elapsed − the bot's own `get_move` time. This covers the pipes, the SIGCONT wake, JSON and the runner's board rebuild.
- **overcharge** = charged − the bot's own `get_move` time. This is what the clock takes beyond the bot's work, after the allowance.
- **slot work** = the median time of the fixed loop on each vCPU. It shows the compute spread across slots.

**Machine.** On AC power (`Win32_Battery.BatteryStatus = 2`). The Windows power mode can't be read from the registry on this build, so it is not recorded. T07b showed that battery/Balanced is ~1.9× slower; the RUNBOOK requires AC with "Best performance".

## Results (ms)
| N | moves | overhead median / p95 / p99 / max | overcharge median / p95 / p99 / max | ping RTT median / p99 | slot work max/min | CV |
|---|---|---|---|---|---|---|
| 4 | 1422 | 4.85 / 8.60 / 11.58 / 14.86 | 2.44 / 6.39 / 9.25 / 12.17 | 1.84 / 3.66 | 1.041 | 0.015 |
| 3 | 1058 | 4.66 / 7.80 / 12.47 / 15.48 | 1.97 / 5.07 / 9.82 / 12.46 | 2.14 / 3.30 | 1.025 | 0.010 |
| 2 | 720 | 4.76 / 7.20 / 8.36 / 11.09 | 1.91 / 4.37 / 5.37 / 8.18 | 2.35 / 3.34 | 1.008 | 0.004 |

- The calibrated allowance at N=4 was median 2.36 ms, max 3.02 ms. The 30 ms cap never binds.
- Per-slot overhead medians at N=4 were 4.63–4.92 ms, so no slot is biased.
- Every container was removed at every level, and `docker ps -a --filter label=arena.managed=1` was empty afterwards.

## Reading it
1. **The clock is fair to a few milliseconds.** At N=4 the clock takes a median 2.4 ms per move beyond the bot's own work, with a worst case of 12 ms. Over a 75-move game that's ≈ 0.2 s of a 30 s + 37.5 s budget (< 0.5 %). The README's advice to keep a ≥ 0.2 s margin per move covers the worst single move ~15×.
2. **Raising N costs little.** From N=2 to N=4 the overcharge p99 goes 5.4 → 9.3 ms and the median 1.9 → 2.4 ms.
3. **Slot spread was small this run** (1.04×, CV 1.5 %). T07b measured 1.14–1.17×: WSL vCPUs float over the 155U's P, E and LP-E cores, so the spread varies from run to run. Within a game it's always fair, because both bots share a vCPU. EC2 `c7a.2xlarge` gives uniform cores if it matters.
4. **N=4 fits the hour.** See PLAN §6: typical ≈ 48 min for 15 teams. The whole dry run (checker pass + 74 tournament games with 15 mostly fast dummy bots) took 13.5 min.

## The dry-run tournament, timed (74 games, 4,149 bot moves)
| measure | value |
|---|---|
| charged per move | median 4.3 ms, p99 733 ms (the deliberately slow bot) |
| calibration ping RTT | median 1.53 ms, p99 3.38 ms |
| allowance | median 1.95 ms, max 3.26 ms |
| moves leaving < 0.2 s on the clock | 0 |
| time forfeits | 6, all the deliberate `infinite_loop` bot (flagged at its deadline: ≈ 31 s on the clock after two increments, plus the allowance) |
