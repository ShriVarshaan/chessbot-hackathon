# Event-day runbook

Everything the organiser runs, in order. Commands are run **in WSL Ubuntu** from the checkout in the WSL home (ext4), for example `~/chessbot-hackathon`, with the venv `~/arena-venv`:

```bash
cd ~/chessbot-hackathon
alias arena='~/arena-venv/bin/python -m arena'
```

The live display is opened in the Windows browser at http://localhost:8000.

**Docker safety.** The arena only touches Docker objects labelled `arena.managed=1` (containers) or tagged `arena-bot:*` (images). **Never** run `docker system prune`, `docker image prune -a`, `docker container prune` or any other unscoped cleanup: this laptop holds other images and containers. If cleanup is ever needed:
`docker rm -f $(docker ps -aq --filter label=arena.managed=1)`.

---

## 1. Days before

1. **Laptop power.** Plug in, and set Windows to **"Best performance"**. On battery the same work takes ~1.9× longer (T07b). Check this by eye; it can't be read from the registry on this build.
2. **Docker Desktop.**
   - Settings → Resources: memory **10 GB**. Each game uses 2 × 512 MB, so N=4 needs 4 GB plus headroom.
   - Turn **Resource Saver off**.
   - Under WSL integration, enable the Ubuntu distro.
3. **Checkout and setup** (idempotent):
   ```bash
   git clone https://github.com/ShriVarshaan/chessbot-hackathon.git ~/chessbot-hackathon
   bash ~/chessbot-hackathon/scripts/setup_ubuntu.sh --test
   ```
   This installs packages, creates `~/arena-venv`, builds the `arena-bot` image and runs the full test suite. Never run the event from `/mnt/c`: the store refuses a results dir on a Windows drive, because SQLite WAL is unsafe there.
4. **Starter kit.** Run `arena export-kit` to write `dist/starter_kit.zip`, which includes a python-chess wheel for offline installs. Hand it out (USB or chat).
5. **Rehearse:**
   - `arena dryrun`: the 15 dummy bots end to end. It must print `DRY RUN PASSED`; the report is in `results-dryrun/dryrun_report.txt`. Takes ~30 min.
   - `arena demo --parallel 4`: 8 baseline bots on the live display. Check the display on the projector, then stop it with Ctrl+C.
   - `arena bench-timing --levels 4,3,2`, then `arena timing-report --md docs/TIMING.md`. Use the recommended N on the day (expected N=4; see `docs/TIMING.md`).
6. **Anti-cheat material (optional).** Download a Stockfish binary for Linux and a few well-known open-source Python engines (Sunfish and so on) into a reference folder, one sub-folder per engine. Both are only needed after the event.
7. **EC2 fallback (optional).** Rehearse once (section 8).

## 2. Configuration (`arena.toml`)
- `[tournament] seed`: set a fresh seed and announce it. The round-1 draw is reproducible from it.
- `swiss_rounds = 4` and `knockout_size = 8` for ~15 teams.
- `[time]`: base 30 s, increment 0.5 s, ply cap 150, pace 0.25 s.
  - **Don't lower `pace` below 0.25** for real games. It absorbs kernel work that can't be paused (T07b finding 5).
- `[run] parallel = 4`, or the N the timing report recommends.
- `[checker] extra_allowed_modules`: add a module here if you decide on the day to allow one more.

## 3. Build hours: submissions (rolling)
Check each submission **as it arrives**, not all at the deadline.

```bash
arena import ~/Downloads/team-rocket.zip --team team-rocket --name "Team Rocket"
arena check team-rocket
```

- **Team id:** `a-z`, `0-9` and `-`, up to 32 characters.
- **Name:** at most 40 printable characters; it's shown on the projector.
- **`import`** accepts a zip or a folder and unwraps a single top-level folder. It **rejects**:
  - absolute paths, `..` and symlinks
  - nested zips
  - more than 50 files, or more than 1 MB once unpacked
  
  A rejection prints `REJECTED <team>: <reason>`; tell the team.
- **`check`** runs the static rules, then 2 sandboxed games against `random_bot` (40-ply cap).
  - The paste-back report is `results/checks/<team>.txt`. It starts with **PASS** or **FAIL** and explains every problem in plain words.
  - Only a **PASS** registers the snapshot the tournament will use: `results/snapshots/<team>-<hash>/`, read-only.
- **Re-submission (before `start`):** `import` again, then `check` again. The tournament always plays the last snapshot that **passed**. A failing re-submission leaves the previous passing one in place; tell the team.
- **After `start`, submissions are frozen.** `check` refuses to run once the tournament has started or while a runner is live, because a check would share CPUs with live games and change a team's code mid-event. `--force-midevent` overrides this, for example to fix an organiser mistake. It runs the check on CPUs above the live slots, and a PASS changes that team's code for its later games.
- **`--allow-unchecked`** plays the smoke games despite rule findings, to see what a bot would do. It **never admits** the team.
- **Check everything at once:** `arena check --parallel 2` checks every imported team.
- **Status:** `arena status` shows the registered teams. `start` refuses to run while any team lacks a passing snapshot; either fix that team or `dq` it.

## 4. Running the tournament

```bash
arena start --parallel 4          # blocks; prints one line per game start / end
```

- Open **http://localhost:8000** in the Windows browser and press F11.
  - Tabs: Boards / Standings / Bracket. Keys 1, 2 and 3 switch tabs too.
  - For a second screen: prefer an SSH tunnel or a direct cable, so the display stays on 127.0.0.1.
    - If you must use the LAN, run `arena start --host 0.0.0.0` and open `http://<laptop-ip>:8000`. Allow port 8000 in the Windows firewall **for the second screen's IP only**.
    - The server caps connections (64) and drops idle sockets after 10 s, but it shares the referee process, so don't expose it to the whole venue network.
- **Swiss:** 4 rounds, and every pairing plays both colours from the same opening. Each round is a barrier: the next round is paired only when the previous one is complete.
- **Knockout:** the top 8 by Swiss standings.
  - QF and SF are 2 games, the Final is 4.
  - A tied match goes to Armageddon (the higher seed is Black with draw odds; W 30 s / B 20 s).
- When the champion is decided, the runner prints it and exits.

### Controls (from a second WSL terminal, live)
| Command | Effect |
|---|---|
| `arena status` | phase, round, game counts, problems, standings |
| `arena pause` | start nothing new; running games finish |
| `arena pause --now` | also stop running games; they're replayed later, at no cost to anyone |
| `arena resume` | carry on |
| `arena set-parallel 3` | change games at once, live (1..8). Lowering lets surplus games finish first |
| `arena rerun S2-B3-G1` | void that result and play the game again. Refused once later rounds are paired, unless `--force` |
| `arena dq team-x --reason "copied engine"` | removes them from future pairings; unstarted games become forfeit wins for their opponents |
| `arena dq team-x --reason "..." --void` | also annuls all their Swiss games (each opponent gets the bye value) |
| `arena export` | standings / bracket / games as CSV + JSON in `results/export/` |

Admin commands go through the database and work whether the runner is up or down. If it is down, they apply when it starts.

### How games are judged
- **Losses** are always the bot's own fault:
  - illegal move (including a missing promotion piece)
  - running out of time (even against a lone king)
  - a crash or exception
  - bad output
  - not starting within 10 s
- **Draws** are automatic, with no claims: stalemate, insufficient material, threefold repetition, 50 moves, or 150 plies.
- **Infrastructure problems are never scored.** A container that won't start, a worker crash or Docker errors abort the game and re-queue it. After 2 retries the game becomes **NEEDS ADMIN** and the tournament pauses with a message. Fix the cause, then `arena rerun <game>` and `arena resume`.

## 5. Recovery
| Situation | Action |
|---|---|
| Ctrl+C, runner crash, terminal closed | `arena start` again. Games that were running are replayed; finished games are kept; the pairings are already stored, so nothing changes |
| A second `start` | refused (runner lock). Only one runner per results dir |
| Laptop reboot / Docker Desktop restart | restart Docker Desktop, wait until it's green, then `arena start`. Stale containers are swept by label at startup |
| `NEEDS ADMIN` | `arena status` shows the reason. Common cause: Docker unhealthy. Then `arena rerun <game>` and `arena resume` |
| Display shows "reconnecting…" | it reconnects by itself once the runner is up. Refresh the page if needed |
| A bot misbehaves in a way the rules didn't foresee | `arena pause`, decide, then `rerun` or `dq` |
| Want a clean restart with the same teams | `arena start --fresh`. The old tournament moves to `results/old-<time>/`; nothing is deleted |

**Backups:** between phases (after Swiss, after the knockout), copy `results/` to a USB stick:
`cp -r ~/chessbot-hackathon/results /mnt/d/arena-backup-$(date +%H%M)`.

## 6. After the event
- `arena export`; the PGNs are in `results/pgn/` and `results/all_games.pgn`.
- **Anti-cheat** (evidence for a human, never an automatic DQ):
  ```bash
  arena anticheat --stockfish ~/stockfish/stockfish --refs ~/reference-engines --phase knockout
  ```
  - It reports, per team, the engine top-1/top-3 match rate and ACPL. Flag: top1 ≥ 70 % and ACPL ≤ 20 over ≥ 40 moves.
  - It also reports code similarity between teams and against the reference engines (the kit template is ignored).
  - Read the flagged code before deciding anything; the report is in `results/anticheat/`.
- `arena timing-report` summarises per-move timing of the real event: close calls and time forfeits.

## 7. Timing and fairness notes
- The referee's clock is authoritative. Each move is charged `max(0, elapsed − allowance)`, where the allowance is the median supervisor ping RTT plus 0.5 ms, capped at 30 ms. At N=4 on AC the referee takes a median ~1.6 ms per move beyond the bot's own work (p99 ≤ 6.5 ms).
- Both bots of a game share one pinned vCPU and are frozen (SIGSTOP) outside their own turn: no pondering.
- Across games, slots differ by up to ~15 % in CPU speed on this laptop, because WSL vCPUs float over P, E and LP cores. EC2 has uniform cores.
- The README advises teams to keep a ≥ 0.2 s safety margin per move.

## 8. EC2 fallback (c7a.2xlarge, Ubuntu 24.04)
1. Launch `c7a.2xlarge` (8 vCPU, 16 GB), Ubuntu 24.04 AMI, 30 GB gp3, with your key pair.
   - Security group: SSH from your IP only.
   - Paste `scripts/ec2-user-data.sh` as user data.
   - Cost: ≈ $0.4–0.5/h (check current regional pricing). Set a billing alarm at £10.
2. `ssh -L 8000:localhost:8000 ubuntu@<ip>`, then `sudo tail -f /var/log/arena-setup.log` until `ARENA-SETUP-DONE`. The tests run as part of the setup.
3. Use `--parallel 7` there: 8 vCPUs, one reserved.
4. To move a running event over:
   - Copy `results/` and `submissions/` to the **same absolute path** (snapshot paths are stored as absolute paths): `sudo mkdir -p /home/<laptop-user> && sudo chown ubuntu …`, then `rsync -a`.
   - Or re-`import` and `check` every team, then `start`; finished games are kept.
5. Open http://localhost:8000 on the laptop through the SSH tunnel.
6. **Terminate the instance afterwards.**
