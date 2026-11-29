# Project skills: provenance

All skills here are vendored copies, read in full before installing (2026-11-29).
They are project-scoped: nothing was installed into `~/.claude/`.
To update one, re-clone the source at a newer commit, re-read the diff, and copy it over.

| Skill | Source repo | Commit | Licence | What it's for here |
|---|---|---|---|---|
| `webapp-testing` | github.com/anthropics/skills (`skills/webapp-testing`) | e4bb5d9 (2026-11-16) | Apache-2.0 | Headless Playwright checks of the live 4-board display (animation, grid resize, SSE reconnect). |
| `frontend-design` | github.com/anthropics/skills (`skills/frontend-design`) | e4bb5d9 | Apache-2.0 | Design direction for the projected display page. |
| `docker-build-strategies` | github.com/docker/skills (`skills/docker-build-strategies`) | 1994377 (2026-11-27) | Apache-2.0 | Hardened, pinned, non-root bot sandbox image. |
| `docker-destructive-guardrails` | github.com/docker/skills (`skills/docker-destructive-guardrails`) | 1994377 | Apache-2.0 | Stops agents from pruning or removing the host's other Docker images and containers. |
| `test-driven-development` | github.com/obra/superpowers (`skills/test-driven-development`) | 22f0b46 (2026-11-03) | MIT | Test-first for pairing, tiebreaks, bracket and clock logic. |
| `systematic-debugging` | github.com/obra/superpowers | 22f0b46 | MIT | Root-cause debugging for sandbox and timing issues. |
| `verification-before-completion` | github.com/obra/superpowers | 22f0b46 | MIT | No "done" or push without fresh test output. |
| `using-git-worktrees` | github.com/obra/superpowers | 22f0b46 | MIT | One worktree per parallel subagent task. |
| `requesting-code-review` | github.com/obra/superpowers | 22f0b46 | MIT | Reviewer-subagent prompt template (diff range, severity levels, verdict). |
| `dispatching-parallel-agents` | github.com/obra/superpowers | 22f0b46 | MIT | Rules for splitting independent work across parallel agents. |

## Files deliberately omitted
- docker/skills: `evals/`, `agents/openai.yaml`, `skill.yaml` (Docker's own skill-eval and Codex metadata, not used at runtime).

## Considered and not installed
- `obra/superpowers: subagent-driven-development`: forbids parallel implementers, keeps its own ledger in `.superpowers/`, and wants work kept off `main`. All three conflict with this project's process (parallel worktrees, `docs/PROGRESS.md`, orchestrator merges to `main`). Its useful ideas (a brief file per task, the diff handed to the reviewer as a file, recording the base commit, implementers never spawning subagents) go into the project's orchestration rules in `CLAUDE.md`, written with the plan.
- `writing-plans`, `executing-plans`, `brainstorming`, `finishing-a-development-branch` (superpowers): overlap with the project's own plan and PROGRESS process.
- Community pytest / Docker skills (skills.sh, claudskills.com registries): unknown authors, nothing beyond the above.

## Notes for agents
- Superpowers skills refer to each other as `superpowers:<name>`. Here the same skills are named without the prefix.
- Where a skill's process conflicts with `CLAUDE.md` or `docs/PLAN.md`, the project files win.
