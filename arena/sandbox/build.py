"""Build the bot sandbox image.

    python -m arena.sandbox.build [--docker CMD]

Stages `arena/sandbox/Dockerfile` and `starter_kit/harness/*.py` into a fresh temporary build
context (nothing else from the repo can leak into the image), then builds it labelled
`arena.managed=1` and tagged `arena-bot:<content-hash>` and `arena-bot:1` (the tag arena.toml
uses). The content hash covers the Dockerfile (which pins the base image by digest and the chess
version) and every harness source file, so any change to the trusted code yields a new tag.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
DOCKERFILE = HERE / "Dockerfile"
HARNESS_DIR = HERE.parent.parent / "starter_kit" / "harness"
IMAGE_REPO = "arena-bot"
STABLE_TAG = f"{IMAGE_REPO}:1"
LABEL = "arena.managed=1"


def harness_files(harness_dir: Path = HARNESS_DIR) -> dict[str, bytes]:
    """The trusted harness sources that go into /opt/harness (top-level *.py only)."""
    return {p.name: p.read_bytes() for p in sorted(harness_dir.glob("*.py")) if p.is_file()}


def content_hash(dockerfile: bytes, files: dict[str, bytes]) -> str:
    """12 hex digits of SHA-256 over the Dockerfile and the (name, bytes) pairs, length-framed."""
    h = hashlib.sha256()

    def put(data: bytes) -> None:
        h.update(len(data).to_bytes(8, "big"))
        h.update(data)

    put(dockerfile)
    for name in sorted(files):
        put(name.encode("utf-8"))
        put(files[name])
    return h.hexdigest()[:12]


def stage(dest: Path) -> str:
    """Write the build context into `dest`; return the content hash."""
    dest = Path(dest)
    dockerfile = DOCKERFILE.read_bytes()
    files = harness_files()
    (dest / "Dockerfile").write_bytes(dockerfile)
    (dest / "harness").mkdir()
    for name, data in files.items():
        (dest / "harness" / name).write_bytes(data)
    return content_hash(dockerfile, files)


def build(docker_cmd: str = "docker", quiet: bool = False) -> str:
    """Build and tag the image; return `arena-bot:<hash>`. Raises CalledProcessError."""
    with tempfile.TemporaryDirectory(prefix="arena-bot-ctx-") as ctx:
        digest = stage(Path(ctx))
        tag = f"{IMAGE_REPO}:{digest}"
        cmd = [docker_cmd, "build", "--label", LABEL, "-t", tag, "-t", STABLE_TAG]
        if quiet:
            cmd.append("--quiet")
        cmd.append(ctx)
        env = dict(os.environ, DOCKER_BUILDKIT="1")
        subprocess.run(cmd, check=True, env=env)
    return tag


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m arena.sandbox.build")
    parser.add_argument("--docker", default="docker", help="docker CLI to use")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    if shutil.which(args.docker) is None:
        print(f"error: {args.docker!r} not found on PATH", file=sys.stderr)
        return 2
    try:
        tag = build(args.docker, quiet=args.quiet)
    except subprocess.CalledProcessError as exc:
        print(f"error: docker build failed (exit {exc.returncode})", file=sys.stderr)
        return 1
    print(f"built {tag} (also tagged {STABLE_TAG})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
