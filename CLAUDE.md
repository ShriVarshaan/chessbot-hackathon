# chessbot-hackathon: working rules

> **Revised 2026-12-01:** remaining work is done natively in one session (main model Sonnet), one milestone at a time. There are no implementation or reviewer subagents and no worktrees. The only exceptions are one Opus subagent for the sandbox/referee security review and Haiku subagents for bulk mechanical work. Run the tests after each milestone, then commit and push. See PLAN.md, "Execution approach (revised 2026-12-01)". The "Roles" and "Task loop" sections below are historical.

## Start of every session
1. Read `docs/PROGRESS.md` (where we are), then `docs/PLAN.md` (what we're building), then `git log --oneline -20`.
2. Trust PROGRESS and git over memory. A task marked complete there is done; don't redo it.

## Roles
- **Orchestrator (main session, Opus):** plans, writes briefs and contracts, dispatches subagents, reviews, merges to `main`, and owns PROGRESS, commits and pushes. It doesn't write large modules itself.
- **Subagents** are defined in `.claude/agents/`, and the model and effort per task are listed in PLAN §4.2. Authorised per-dispatch effort overrides: **T10c and T14 run `implementer` at effort `high`**.
- Every implementation task gets a reviewer that didn't write the code. Sandbox, runner/supervisor, scheduler cleanup and checker tasks get `security-reviewer` (Opus).

## Task loop (per task Txx)
1. Write `docs/briefs/Txx.md` and commit it on `main`. It holds the goal, verbatim contracts, owned files, files not to touch, acceptance tests, commands and the report contract.
2. `git worktree add .worktrees/Txx -b task/Txx-<slug> main`, then record BASE (`git rev-parse main`) in PROGRESS. Worktrees are created manually, not with `isolation: worktree`, so that BASE is known.
3. Dispatch with one line of context, the brief path, the absolute worktree path, and the report path `docs/reports/Txx.md`. Implementers never spawn subagents.
4. Review: `git diff BASE..task/Txx > <scratch>/Txx.diff`, then dispatch the reviewer with the brief, report, diff and worktree paths.
5. Fix loop: resume the same implementer with the findings, then run a scoped re-review. After 3 rounds, escalate one model tier and log a ruling in PROGRESS.
6. Merge: `git merge --no-ff task/Txx-<slug>`, run the full suite on `main`, then `git worktree remove .worktrees/Txx`, then update PROGRESS.
- Parallel tasks must own disjoint files. Contract files (`arena/models.py`, `docs/PROTOCOL.md`) change only through the orchestrator.

## Git
- Conventional commits (`feat:`, `fix:`, `test:`, `docs:`, `chore:`). Commit after each working change.
- Push `main` only after a milestone's verification passes (PLAN §3). Never force-push, never rewrite history.
- Update and commit `docs/PROGRESS.md` at every milestone and before stopping. Keep its unmerged-branches list accurate.

## Docker safety
- Everything we create is labelled `arena.managed=1`, and image tags start with `arena-`.
- Cleanup is by that label only. **Never** `docker system prune`, `image prune -a`, `container prune` or anything unscoped. The machine has the owner's other images and containers (follow the `docker-destructive-guardrails` skill).

## Commands
- Fast tests: `python -m pytest -m "not docker"`. These run on Windows and in WSL.
- Sandbox tests and the demo run in WSL Ubuntu: `wsl -d Ubuntu -- bash -lc "cd <repo-in-wsl> && python3 -m pytest -m docker"`.
- Host Python is 3.14 and `py -3.12` is also available. The sandbox uses Python 3.12.

## Conventions
- The participant kit lives in `starter_kit/` and must never import `arena`. `arena` imports `harness` from `starter_kit/` (`arena/__init__.py` puts it on `sys.path`).
- `.gitattributes` forces LF line endings. Keep it that way, because shell scripts run inside Linux containers.
