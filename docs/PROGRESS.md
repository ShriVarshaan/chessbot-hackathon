# Progress

Last updated: 2026-11-29. Read this file, then `docs/PLAN.md`, then `git log`.

## Current milestone
**M0: Bootstrap, contracts, topology spike.** Not started. Waiting for the go-ahead to begin implementation.

## Completed
| Step | Commit | Evidence |
|---|---|---|
| Step 1: 10 project-scoped skills vendored into `.claude/skills/` (provenance in `SOURCES.md`) | `16cb62d` | Pushed to `origin/main`; Claude Code lists all 10 skills |
| Plan approved by organiser and saved as `docs/PLAN.md` | (this commit) | Approved 2026-11-29 |

## Next steps (M0, in order)
1. T00a (orchestrator):
   - write `.claude/agents/*.md` (9 agents, PLAN §4.1) and `CLAUDE.md`
   - write the contracts: `arena/models.py`, `docs/PROTOCOL.md` with the display event schema
   - write the T00b and T00c briefs and the malicious-bot spec
2. T00b (scaffolder): `.gitignore`, `.gitattributes`, `pyproject.toml`, requirements files, skeleton packages, `arena.toml`.
3. T00c (systems-engineer): topology/latency spike comparing Windows host and WSL Ubuntu; record the numbers here.
4. Verify M0 (PLAN §3), push, update this file.

## Task status
| ID | Status | Branch | Worktree | BASE | Review verdict |
|---|---|---|---|---|---|
| (none started) | | | | | |

## Unmerged branches
None.

## Open decisions
None. All rule questions were answered (PLAN §0 ✅ rows).

## Known issues
- Git on Windows warns about LF→CRLF line endings for the skill files; `.gitattributes` (`eol=lf`) lands in T00b.

## Environment facts
- Laptop: Intel Core Ultra 7 155U (2P+8E+2LP, 14 threads), 15.5 GB RAM, Docker Desktop 28.3 (14 vCPUs, ~7.5 GB).
- WSL distro `Ubuntu` 24.04.4: Python 3.12.3, Docker CLI 29.1.3. Host Python 3.14.2; `py -3.12` is also available.
- `gh` CLI is not installed. Remote: `origin` → github.com/ShriVarshaan/chessbot-hackathon.

## Rulings log
- 2026-11-29: the referee runs in WSL Ubuntu (same as EC2), with a portable fallback to the Windows host; T00c confirms the choice.
- 2026-11-29: worktrees are created manually from local `main`, not with `isolation: worktree`.
