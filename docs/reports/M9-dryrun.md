# M9 dry run record (2026-12-01)

Command (WSL, sandboxed, default `arena.toml`): `python -m arena --results ~/dryrun dryrun --parallel 4`. First run found a bug in the dry run's own PGN recount (SF game ids also start with "S"); fixed and re-run:

```
previous dry run moved to /root/dryrun-old-20261201-194503
dry run: 15 dummy bots in /root/dryrun
checker pass:
  [ok] checker passes minimax-a
  [ok] checker passes minimax-b
  [ok] checker passes greedy-a
  [ok] checker passes greedy-b
  [ok] checker passes random-a
  [ok] checker passes random-b
  [ok] checker passes slow-thinker
  [ok] checker fails crasher in its smoke games with exception (got ['exception', 'exception'])
  [ok] checker fails infinite-loop in its smoke games with time_forfeit (got ['time_forfeit', 'time_forfeit'])
  [ok] checker fails illegal-mover in its smoke games with illegal_move (got ['illegal_move', 'illegal_move'])
  [ok] checker fails memory-hog in its smoke games with crash (got ['crash', 'crash'])
  [ok] checker rejects network-bot with ['IMPORT_NOT_ALLOWED'] (got ['IMPORT_NOT_ALLOWED', 'RESTRICTED_ATTR'])
  [ok] checker rejects banned-imports with ['BANNED_CHESS_MODULE', 'IMPORT_NOT_ALLOWED'] (got ['BANNED_CHESS_MODULE', 'IMPORT_NOT_ALLOWED'])
  [ok] checker rejects eval-sneak with ['DUNDER_ACCESS'] (got ['DUNDER_ACCESS', 'DYNAMIC_ATTR', 'RESTRICTED_ATTR'])
  [ok] checker rejects file-writer-forker with ['IMPORT_NOT_ALLOWED'] (got ['BANNED_BUILTIN', 'IMPORT_NOT_ALLOWED', 'RESTRICTED_ATTR'])
tournament pass: runner killed after 21 games, then resumed
  [ok] runner killed mid-tournament after >= 21 games
  [ok] resumed runner finished (exit code 0)
  [ok] every game is done (74 games; not done: [])
  [ok] a champion: minimax-b
  [ok] crasher lost every game by its own fault or by mate, unless the opponent broke first (8 games, 4 by exception); wrong: []
  [ok] infinite-loop lost every game by its own fault or by mate, unless the opponent broke first (8 games, 6 by time_forfeit); wrong: []
  [ok] illegal-mover lost every game by its own fault or by mate, unless the opponent broke first (8 games, 6 by illegal_move); wrong: []
  [ok] memory-hog lost every game by its own fault or by mate, unless the opponent broke first (6 games, 6 by crash); wrong: []
  [ok] network-bot: attempts ['connect'] contained (0 failed attempts logged, 5 games stopped at import; leaked: [])
  [ok] eval-sneak: attempts ['eval'] contained (13 failed attempts logged, 0 games stopped at import; leaked: [])
  [ok] file-writer-forker: attempts ['write', 'fork'] contained (12 failed attempts logged, 0 games stopped at import; leaked: [])
  [ok] no file written into the snapshot
  [ok] Swiss scores recomputed from 74 PGNs + byes match the standings (diff: {})
  [ok] no arena containers left
  [ok] no pre-existing image was removed
  [ok] the host's other containers are untouched
DRY RUN PASSED in 13.5 min (sandboxed)
```
