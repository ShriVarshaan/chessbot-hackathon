"""`python -m arena export-kit`: dist/starter_kit.zip for participants (PLAN 2.10).

The zip holds `starter_kit/` without caches, plus `vendor/` with a python-chess wheel so
teams can install offline (`pip install vendor/chess-1.11.2*`). The wheel is built once with
`pip wheel` (needs network, or a wheel passed with --wheel); `--no-vendor` leaves it out.
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / "starter_kit"
CHESS_REQ = "chess==1.11.2"
SKIP = {"__pycache__", ".pytest_cache", ".DS_Store", "vendor"}


def kit_files(kit: Path = KIT) -> list[Path]:
    out = []
    for p in sorted(kit.rglob("*")):
        rel = p.relative_to(kit)
        if any(part in SKIP or part.endswith((".pyc", ".pyo")) for part in rel.parts):
            continue
        if p.is_file() and not p.is_symlink():
            out.append(p)
    return out


def build_wheel(dest: Path) -> Path:
    r = subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-deps", "-q", "-w", str(dest),
                        CHESS_REQ], capture_output=True, text=True, timeout=300)
    wheels = sorted(dest.glob("chess-1.11.2*.whl"))
    if r.returncode != 0 or not wheels:
        raise RuntimeError(f"pip wheel {CHESS_REQ} failed (offline? pass --wheel PATH or "
                           f"--no-vendor): {(r.stderr or r.stdout).strip()[-400:]}")
    return wheels[0]


def export_kit(out: Path, wheel: Path | None = None, vendor: bool = True) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="arena_kit_") as tmp:
        if vendor and wheel is None:
            wheel = build_wheel(Path(tmp))
        tmp_zip = out.with_suffix(".zip.part")
        with zipfile.ZipFile(tmp_zip, "w", zipfile.ZIP_DEFLATED) as zf:
            for p in kit_files():
                zf.write(p, "starter_kit/" + p.relative_to(KIT).as_posix())
            if vendor and wheel is not None:
                zf.write(wheel, "starter_kit/vendor/" + Path(wheel).name)
        tmp_zip.replace(out)
    return out
