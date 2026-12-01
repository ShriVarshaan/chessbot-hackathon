# M13 final security review (Opus security-reviewer), 2026-12-01

**Scope:** everything added since `44c2a83`:
- the checker and import path
- the snapshots
- the display server
- the CLI additions (dryrun, kit, anticheat, timing)
- the scheduler FEN change
- the setup scripts

**Verdict:** With fixes. Nothing was Critical, and nothing in this diff weakens the container/supervisor boundary. All findings were fixed in the commit that adds this record.

| # | Sev | Finding | Fix |
|---|---|---|---|
| I1 | Important | Zip entry names with escape codes (e.g. OSC 52) reached the organiser's terminal and the paste-back report through findings | Non-printable names, and parts ending in `.` or a space, are rejected at import. Findings in the text/JSON reports go through `clean_bot_text`, capped at 200 |
| I2 | Important | `check` could run mid-event: it shared slot CPUs with live games and swapped a team's code. `--allow-unchecked` could admit a team | `check` is refused once the tournament has started or while the runner lock is held, unless `--force-midevent`, which uses CPUs above the live slots. `--allow-unchecked` never sets a snapshot |
| I3 | Important | Display server: no socket timeout and no connection cap; risky when bound to 0.0.0.0 (fd/thread exhaustion in the referee process) | Handler timeout of 10 s; at most 64 connections, extra ones closed. The RUNBOOK prefers a tunnel or a firewall rule scoped to the second screen |
| M1 | Minor | Windows only: NTFS junctions were followed by the folder copy | Junctions are refused in `_copy_tree` and skipped in `_files` |
| M2 | Minor | A corrupt deflate stream, a file/dir clash or an over-long path crashed `import` with a traceback | `zlib`/`lzma`/`OSError` become `SubmissionError` (`REJECTED`) |
| M3 | Minor | Race: the static check and the snapshot read the folder separately | The snapshot is taken first and the rules run on the snapshot. The submission dir is replaced atomically (rename the old copy aside first) |
| M4 | Minor | Snapshot reuse trusted a 32-bit name | Snapshots are named with 16 hex characters and the full hash is verified before reuse |
| M5 | Minor | `check --parallel` wasn't clamped to Docker's CPUs | Clamped to `available_cpus()` |

**Held under attack:**
- zip-slip variants, symlinks, zip bombs (streamed), 200k-entry zips, nested archives
- snapshot modes 0444/0555, never following symlinks on Linux
- FAIL never admits a team
- check containers swept by run id
- server traversal and encoding tricks, 405, 414
- SSE never blocks `sink`
- ASCII JSON
- no unscoped Docker cleanup anywhere

**Verification after the fixes:**
- Windows `-m "not docker"`: 839 passed
- WSL `-m "not docker"`: 891 passed
- WSL `-m docker`: 46 passed
- 0 leftover containers
- unsandboxed small dry run: PASSED
