# T00c: Topology and latency spike (2026-11-29)

Measured by the systems-engineer subagent. Raw data and scripts live in session scratch (`scratchpad/T00c/`, not durable), with a WSL copy in `~/t00c`. The numbers below are the record.

**Conditions:** laptop **on battery** (72 %), Windows *Balanced* plan, background load 5–15 %. Docker Desktop 28.3.0, kernel 6.6.87.2-microsoft-standard-WSL2, 14 vCPUs.
- **A** = Windows Python 3.14 → `docker.exe`
- **B** = WSL Ubuntu Python 3.12.3 → Docker CLI over the unix socket, run from ext4

Cells read n · median · p95 · p99 · max, in **ms**.

**Method:** `docker run -i --init --network=none` per container. A per-container reader thread stamps `perf_counter()` as `readline(65537)` returns. There's one OS process per game. Each game's two containers are pinned to one vCPU. W echoes immediately; B busy-loops 50 ms and then echoes.

## 1. Echo round trip, one idle container (n=500)
| scenario | A | B |
|---|---|---|
| back-to-back | 1.43 · 2.93 · 4.88 · 6.68 | 0.88 · 1.38 · 1.79 · 3.02 |
| back-to-back, `--log-driver=none` | 1.32 · 2.17 · 3.00 · 4.28 | 0.73 · 1.19 · 1.47 · 1.66 |
| paced 0.25 s (n=120) | 4.86 · 8.15 · 20.7 · 40.8 | 2.93 · 4.21 · 4.72 · 11.8 |

## 2. Four concurrent games (8 containers), immediate-echo round trip (n=2000)
| scenario | A | B |
|---|---|---|
| default log driver | 2.29 · 4.59 · 8.25 · 24.8 | 1.64 · 2.52 · 3.61 · 9.55 |
| `--log-driver=none` | 2.30 · 3.78 · 7.03 · 16.4 | 1.78 · 2.60 · 3.17 · 7.26 |
| paced 0.25 s (n=400) | 4.82 · 8.88 · 11.0 · 18.1 | 2.98 · 4.58 · 6.35 · 11.1 |

Per-game medians are within ~0.1 ms of each other, so no slot is biased. Charged excess over the allowance from unpaced pings, paced: A median 2.82, p99 9.3; B median 1.77, p99 5.1. The fix is R2.

## 3. 10 MB/s stderr flood from a 5th container
No measurable effect on the other games in either topology, whether the flood runs in its own process or shares a game's process. `--log-driver=none` gives the tightest maxima. The default json-file driver writes ~600 MB/min to the VM disk. Worst outlier seen: 60 ms on A.

## 4. Container lifecycle with full sandbox flags (n=20)
`run -i` → first line: ~0.5–0.63 s median (max 1.25 s with chess on A). Whole lifecycle including inspect and `rm -f`: A ~0.9–0.95 s, B ~0.75–0.88 s. Individual CLI calls on A cost about 2× those on B.

## 5. `--log-driver=none` + `-i` attach: works
stdout and stderr both arrive; `docker logs` refuses (expected).

## 6. Process limit
`python:3.12-slim` + chess under `--init`: 2 pids, 1 thread each. With `--pids-limit=3`, tini + supervisor + a child that imports chess **works**, and in the child `fork`, threads and subprocess all fail with EAGAIN. A joined thread's pid isn't reaped immediately, so with an exact limit the supervisor must never create anything transient. `docker exec` into a sandbox is impossible.

## 7. SIGSTOP/SIGCONT (uid 10001, no caps, no-new-privs)
Stop+cont pair: 0.075 ms median, 6.8 ms max. **Child CPU while stopped: 0 ns.** The SIGCONT tail (p95 4–5 ms) comes from the woken child preempting the signaller on the shared CPU, which R3 fixes.

## 8. CPU-speed spread (~0.45 s pure-Python loop)
- Solo, per vCPU 1–8: max/min 1.106, with high noise inside each vCPU from P/E core migration.
- 4 running at once: spread 1.035–1.051, but **~30 % slower than solo**.
- 8 at once: spread 1.118, ~70 % slower.
- On battery. **Repeat on AC power with "Best performance" before T07b picks N.**

## Recommendation (accepted)
**Topology B (WSL Ubuntu)** for the event: 1.5–2× better medians and 2–4× better tails. A remains a development fallback. The 30 ms allowance cap is sane and never binds. The 0.25 s pacing is sane.

## Protocol changes (accepted by the orchestrator; applied to PROTOCOL.md v1.1)
- **R1** Stamp `t_send` immediately **before** the write. `elapsed = max(0, t_recv − t_send)`; one negative round trip was seen with the post-flush stamp.
- **R2** Calibrate the allowance with 10 pings spaced `pace` apart, interleaved White/Black (~2.5 s per game, off-clock), so the idle-link wake-up cost is included.
- **R3** The supervisor writes `go` into the child's pipe while the child is still stopped, then SIGCONTs.
- **R4** The supervisor is single-threaded (`select`/`poll`), spawns the child exactly once, and creates no other tasks.
- **R5** Referee side: one stdout reader thread + one stderr drain thread per container; `--log-driver=none`.
- **R6** Scheduler: keep N fixed within a stage; run the event on AC in "Best performance"; re-measure before choosing N.
- **R7** Start a game's two containers concurrently. Only `hello` → `ready` is sequential.
