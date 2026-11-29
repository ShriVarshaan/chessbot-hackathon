# Rules common to every task brief

Read this together with your own `Txx.md`. Where they conflict, your `Txx.md` wins.

## Where you work
- Work ONLY in the absolute worktree path from your dispatch (branch `task/Txx-*`). Never touch `main` or other worktrees. Never push, never merge.
- Edit only the files your brief lists under **You own**. If you need a change elsewhere, stop and say so in your report.
- **Contract files are read-only:** `arena/models.py`, `docs/PROTOCOL.md`, `docs/PLAN.md`, `docs/PROGRESS.md`, `docs/briefs/*`, `CLAUDE.md`, `.claude/**`, `pyproject.toml`, `arena.toml`, `requirements*.txt`, `starter_kit/harness/__init__.py`, `arena/__init__.py`.
- Never spawn subagents.

## Environment
- Windows 11 laptop. The Bash tool is Git Bash; PowerShell is also available. `python` is 3.14 with pytest and `chess==1.11.2`.
- Linux is available through WSL: `wsl.exe -d Ubuntu -- bash -lc "cd /mnt/c/Users/varsh/Documents/chessbot-hackathon/.worktrees/Txx && ..."`. That has Python 3.12.3; for tests there, create `~/arena-venv` once (`python3 -m venv ~/arena-venv && ~/arena-venv/bin/pip install chess==1.11.2 pytest`).
- Run tests from the worktree root. `pyproject.toml` already sets `pythonpath = [".", "starter_kit"]`, so `import arena` and `import harness` both work. Markers: `docker`, `slow`. Tests that need POSIX should use `pytest.mark.skipif(sys.platform == "win32", ...)`.
- Docker: label anything you create `arena.managed=1` and clean up only by that label. **Never prune.** The machine holds the owner's unrelated images and containers.

## How you work
- Test-first: write the failing test, watch it fail, implement, watch it pass. Expected values are hand-derived literals, never computed with the code under test.
- No sleeps in unit tests when an injectable clock can do the job. Real-time tests get generous tolerances and the `slow` marker if they take more than ~10 s.
- Standard library + `chess` only, unless your brief says otherwise.

## Done means
1. Your brief's verification commands pass, and you paste their real output in your report.
2. `python -m pytest -m "not docker"` from the worktree root passes. Report any failure by name, even ones you didn't cause.
3. Committed on your branch with conventional messages, each ending with:
```
Co-Authored-By: Claude <model you are> <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01HvqdJTvZkXnviJ8ygk3vTh
```

## Report contract
You cannot write report files. Your **final message** is your report, in this order:
1. `STATUS: DONE | DONE_WITH_CONCERNS | NEEDS_CONTEXT | BLOCKED`
2. Commit SHAs
3. Files created or changed
4. Public API, exactly as implemented (signatures)
5. Rulings: each ambiguity you resolved and how
6. Verification output (trimmed to the summary lines plus any failures)
7. Concerns
