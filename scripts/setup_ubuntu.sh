#!/usr/bin/env bash
# One-shot setup for the arena on Ubuntu 24.04: the WSL2 distro on the laptop, or an EC2
# instance (run by ec2-user-data.sh). Idempotent: safe to run again.
#
#   scripts/setup_ubuntu.sh [--repo URL] [--dir PATH] [--test]
#
#   --repo URL   clone the repo into --dir first (EC2); default: use the checkout this script is in
#   --dir PATH   where the checkout lives / goes (default: ~/chessbot-hackathon when cloning)
#   --test       finish with the Docker test suite (pytest -m docker) and a fast-suite run
#
# Never prunes or removes Docker images/containers: it only builds arena-bot:* (labelled
# arena.managed=1).
set -euo pipefail

REPO=""
DIR=""
TEST=0
VENV="${ARENA_VENV:-$HOME/arena-venv}"
while [ $# -gt 0 ]; do
  case "$1" in
    --repo) REPO="$2"; shift 2 ;;
    --dir) DIR="$2"; shift 2 ;;
    --test) TEST=1; shift ;;
    -h|--help) sed -n '2,13p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done

say() { printf '\n== %s\n' "$*"; }
SUDO=""
[ "$(id -u)" -ne 0 ] && SUDO="sudo"
IS_WSL=0
grep -qi microsoft /proc/version 2>/dev/null && IS_WSL=1

say "system"
. /etc/os-release 2>/dev/null || true
echo "${PRETTY_NAME:-unknown OS}; WSL=$IS_WSL"
case "${VERSION_ID:-}" in
  24.04) ;;
  *) echo "WARNING: tested on Ubuntu 24.04 only" ;;
esac

say "packages"
NEED=()
for pkg in python3 python3-venv python3-pip git ca-certificates curl; do
  dpkg -s "$pkg" >/dev/null 2>&1 || NEED+=("$pkg")
done
if [ ${#NEED[@]} -gt 0 ]; then
  $SUDO apt-get update -q
  $SUDO DEBIAN_FRONTEND=noninteractive apt-get install -y -q "${NEED[@]}"
else
  echo "all present"
fi

say "docker"
if ! command -v docker >/dev/null 2>&1; then
  if [ "$IS_WSL" -eq 1 ]; then
    echo "ERROR: no docker CLI in this distro. In Docker Desktop: Settings > Resources >" >&2
    echo "WSL integration > enable this distro, then run this script again." >&2
    exit 1
  fi
  $SUDO DEBIAN_FRONTEND=noninteractive apt-get install -y -q docker.io
  $SUDO systemctl enable --now docker
  if [ "$(id -u)" -ne 0 ]; then
    $SUDO usermod -aG docker "$USER"
    echo "added $USER to the docker group (takes effect at next login; using sudo for now)"
  fi
fi
DOCKER="docker"
docker info >/dev/null 2>&1 || DOCKER="$SUDO docker"
$DOCKER info --format 'engine {{.ServerVersion}}, {{.NCPU}} CPUs, {{.MemTotal}} bytes memory'

say "checkout"
if [ -n "$REPO" ]; then
  DIR="${DIR:-$HOME/chessbot-hackathon}"
  if [ -d "$DIR/.git" ]; then
    git -C "$DIR" pull --ff-only
  else
    git clone "$REPO" "$DIR"
  fi
else
  DIR="${DIR:-$(cd "$(dirname "$0")/.." && pwd)}"
fi
cd "$DIR"
echo "$DIR"
case "$DIR" in
  /mnt/*) echo "WARNING: $DIR is on a Windows drive (drvfs). For the event, clone into the"
          echo "WSL home (ext4): SQLite results there are safe and Docker mounts are fast." ;;
esac

say "python venv ($VENV)"
[ -x "$VENV/bin/python" ] || python3 -m venv "$VENV"
"$VENV/bin/python" -m pip install -q --upgrade pip
"$VENV/bin/python" -m pip install -q -r requirements.txt pytest
"$VENV/bin/python" -c "import chess, sys; print('python', sys.version.split()[0], 'chess', chess.__version__)"

say "sandbox image"
if [ "$DOCKER" = "docker" ]; then
  "$VENV/bin/python" -m arena.sandbox.build
else
  $SUDO "$VENV/bin/python" -m arena.sandbox.build
fi

if [ "$TEST" -eq 1 ]; then
  say "tests"
  "$VENV/bin/python" -m pytest -m "not docker" -q -p no:cacheprovider
  if [ "$DOCKER" = "docker" ]; then
    "$VENV/bin/python" -m pytest -m docker -q -p no:cacheprovider
  else
    $SUDO "$VENV/bin/python" -m pytest -m docker -q -p no:cacheprovider
  fi
  echo "leftover arena containers: $($DOCKER ps -a -q --filter label=arena.managed=1 | wc -l)"
fi

say "ready"
cat <<EOT
Next:
  cd $DIR
  $VENV/bin/python -m arena demo --parallel 4      # then open http://localhost:8000
  $VENV/bin/python -m arena --help
See docs/RUNBOOK.md for the event day.
EOT
