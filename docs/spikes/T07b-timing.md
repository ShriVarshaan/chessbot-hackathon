# T07b: Mini timing check at N=4 (2026-12-01)

**Verdict: GO.** Topology B (referee in WSL Ubuntu, Docker CLI over the unix socket) holds at N=4 on this laptop, comfortably inside the PLAN §3 M10 target (p99 < 20 ms). N=4 stays the default. M10 (T15) re-measures 4/3/2 with longer runs.

## Method
`python -m arena.bench_timing --levels 1,4,4 --games-per-slot 2 --plies 100` (`arena/bench_timing.py`), run in WSL from the `/mnt/c` checkout.
- Real `DockerTransport` games with full sandbox flags. Image `arena-bot:1`, harness `48401f7bf442` (includes the 0.5 ms wake constant).
- One OS process per game. Both containers of game *k* are pinned to vCPU *k* (1..N), and vCPU 0 is left to the host.
- Pace 0.25 s, ply cap 100, 120 s clocks (nobody flags), 2 games per slot per level.
- Both sides run the **timer bot** (`arena/bench_bots/timer`). Each move it does a fixed pure-Python loop (150k iterations), picks a random legal move, and prints its own `get_move` duration to stderr.
- Per move:
  - **overhead** = referee elapsed (`t_recv − t_send`) − the bot's own `get_move` time. This covers the pipe hops, SIGCONT wake, JSON and the runner rebuilding the board from the move list.
  - **overcharge** = `charged` − the bot's own `get_move` time. This is what the clock takes beyond the bot's own work, after the allowance.
- Raw JSON: `results/bench/t07b-ac.json` and `t07b-battery.json` (gitignored; numbers below are the record).

## Results: AC power, "Best performance" (set by the owner), ms
| level | moves | overhead median / p95 / p99 / max | overcharge median / p95 / p99 / max | calib. ping RTT median / p99 | allowance median (max) |
|---|---|---|---|---|---|
| N=1 | 200 | 4.09 / 7.73 / 8.59 / 9.13 | 1.53 / 5.12 / 5.89 / 6.97 | 2.20 / 5.52 | 2.63 (2.96) |
| N=4 (run a) | 800 | 3.89 / 7.48 / 8.52 / 13.00 | 1.59 / 5.21 / 6.47 / 10.02 | 1.81 / 4.21 | 2.35 (2.99) |
| N=4 (run b) | 754 | 4.00 / 7.13 / 7.98 / 14.90 | 1.56 / 4.63 / 5.85 / 12.08 | 1.89 / 3.27 | 2.42 (3.16) |

Per-slot overhead medians at N=4: 3.70–4.19 ms, so no slot is biased.

**CPU-speed spread** (median time of the fixed work per slot):
- N=1: 15.76 ms.
- N=4 run a: 15.64, 15.92, 14.44, 16.50, giving max/min **1.143**, CV 4.8 %.
- N=4 run b: 17.63, 15.19, 17.71, 16.90, giving max/min **1.165**, CV 6.0 %.

Unlike T00c on battery (−30 % at 4 running at once), **N=4 is no slower than N=1** on AC.

## Battery baseline (43 %, Balanced), same method, ms
| level | overhead median / p99 / max | overcharge median / p99 / max | work median per slot | spread |
|---|---|---|---|---|
| N=1 | 6.76 / 11.36 / 12.35 | 3.32 / 8.44 / 8.69 | 26.15 | — |
| N=4 | 6.36 / 13.00 / 14.95 | 2.88 / 9.36 / 11.70 | 30.1–33.3 | 1.106, CV 4.7 % |

On battery the same work takes ~1.9× longer and the overhead is ~60 % higher. **The event must run plugged in on "Best performance"** (RUNBOOK item).

## Findings
1. **Overcharge is small and bounded.** At N=4 on AC, the clock takes a median 1.6 ms and p99 ≤6.5 ms per move beyond the bot's own work, with a worst case of 12 ms. Over a 75-move game that is ~0.1–0.2 s of a 30 s + 37.5 s budget (<0.5 %). The README's ≥0.2 s per-move margin advice covers the worst single move many times over.
2. **The overhead includes the runner's board rebuild**, by design (it is the bot's process doing work for that bot's turn). It's the main reason the overhead median (~4 ms) sits above the ping RTT (~2 ms). The allowance subtracts only the transport part (ping median + 0.5 ms wake).
3. **SIGCONT wake constant is in place.** `GameConfig.wake_allowance = 0.0005` makes `allowance = min(0.030, median ping RTT + 0.0005)` (PROTOCOL 1.3). This is the 0.46–0.55 ms go-minus-ping extra measured in T07a. The 30 ms cap never binds (max allowance seen: 4.09 ms).
4. **Slot spread ≈1.14–1.17× (CV 5–6 %)**, from WSL vCPUs floating over the 155U's P, E and LP-E cores. It's fair within a game, because both bots share one vCPU and alternate. Across games, a bot can get up to ~15 % less compute on an unlucky slot for a whole game. That is accepted for the laptop; EC2 `c7a.2xlarge` (uniform cores) is the fallback if it matters. T15 measures it at 4/3/2 with longer runs.
5. **Pace must stay ≥0.25 s.** Kernel work that SIGSTOP can't interrupt (for example, an in-flight page-fault storm or a large write completing) can run briefly after the bot is stopped. On a shared pinned CPU it then lands in the opponent's turn. The 0.25 s hold between moves absorbs it off both clocks (T07a review, minor 5). Don't lower `pace` below 0.25 s for real games. The 0.05 s pace in the test suite is only for speed.
6. **Cleanup:** every container in every run was removed (`transport.removed` true), and `docker ps -a --filter label=arena.managed=1` was empty afterwards.
