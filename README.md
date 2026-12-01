# Chess bot hackathon arena

Tournament system for a 3-hour Python chess-bot hackathon:
- sandboxed bots (one Docker container per bot per game)
- a submission checker
- Swiss + knockout pairing
- an admin CLI
- a live multi-board display
- adjustable parallelism
- anti-cheat evidence

| You are | Read |
|---|---|
| A participant | [`starter_kit/README.md`](starter_kit/README.md) (shipped as `dist/starter_kit.zip`) |
| The organiser | [`docs/RUNBOOK.md`](docs/RUNBOOK.md) |
| A developer | [`docs/PLAN.md`](docs/PLAN.md), [`docs/PROTOCOL.md`](docs/PROTOCOL.md), [`docs/PROGRESS.md`](docs/PROGRESS.md) |

Quick look (WSL Ubuntu 24.04 or Linux with Docker):

```bash
bash scripts/setup_ubuntu.sh          # venv, sandbox image
~/arena-venv/bin/python -m arena demo --parallel 4
# open http://localhost:8000
```

Tests:
- `python -m pytest -m "not docker"` runs anywhere.
- `python -m pytest -m docker` runs on Linux/WSL with Docker.
