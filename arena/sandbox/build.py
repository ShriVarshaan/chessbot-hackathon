"""Build the bot sandbox image.

    python -m arena.sandbox.build [--docker CMD] [--force | --no-build]

Default: make sure `arena-bot:1` matches the current Dockerfile + harness (its
`arena.harness` label equals the content hash) and rebuild only if it doesn't. `--force`
always rebuilds; `--no-build` only checks and exits 1 when the image is stale or missing.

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
HARNESS_LABEL = "arena.harness"


class StaleImageError(RuntimeError):
    """arena-bot:1 is missing or was built from a different Dockerfile/harness."""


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
        cmd = [docker_cmd, "build", "--label", LABEL, "--label", f"{HARNESS_LABEL}={digest}",
               "-t", tag, "-t", STABLE_TAG]
        if quiet:
            cmd.append("--quiet")
        cmd.append(ctx)
        env = dict(os.environ, DOCKER_BUILDKIT="1")
        subprocess.run(cmd, check=True, env=env)
    return tag


def current_hash() -> str:
    """Content hash of the Dockerfile and harness in this checkout."""
    return content_hash(DOCKERFILE.read_bytes(), harness_files())


def image_hash(docker_cmd: str = "docker", image: str = STABLE_TAG) -> str | None:
    """The `arena.harness` label of `image`, or None if the image doesn't exist."""
    out = subprocess.run(
        [docker_cmd, "image", "inspect", "--format",
         '{{index .Config.Labels "' + HARNESS_LABEL + '"}}', image],
        capture_output=True, text=True, timeout=60)
    if out.returncode != 0:
        return None
    return out.stdout.strip() or None


def ensure_image(docker_cmd: str = "docker", allow_build: bool = True,
                 quiet: bool = True) -> str:
    """Return STABLE_TAG once it matches this checkout, rebuilding it if allowed.

    The scheduler calls this at startup, so games never run on a stale harness.
    Raises StaleImageError (allow_build=False) or CalledProcessError (build failed).
    """
    want = current_hash()
    have = image_hash(docker_cmd)
    if have == want:
        return STABLE_TAG
    if not allow_build:
        raise StaleImageError(f"{STABLE_TAG} has harness hash {have or '(no image)'}, this "
                              f"checkout is {want}: run `python -m arena.sandbox.build`")
    build(docker_cmd, quiet=quiet)
    return STABLE_TAG


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m arena.sandbox.build")
    parser.add_argument("--docker", default="docker", help="docker CLI to use")
    parser.add_argument("--quiet", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--force", action="store_true", help="rebuild even if current")
    mode.add_argument("--no-build", action="store_true", help="only check; exit 1 if stale")
    args = parser.parse_args(argv)
    if shutil.which(args.docker) is None:
        print(f"error: {args.docker!r} not found on PATH", file=sys.stderr)
        return 2
    try:
        if args.force:
            build(args.docker, quiet=args.quiet)
        else:
            ensure_image(args.docker, allow_build=not args.no_build, quiet=args.quiet)
    except StaleImageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except subprocess.CalledProcessError as exc:
        print(f"error: docker build failed (exit {exc.returncode})", file=sys.stderr)
        return 1
    print(f"{STABLE_TAG} is current (harness {current_hash()})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
