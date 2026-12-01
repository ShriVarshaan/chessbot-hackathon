"""Check your bot before you submit it.

    python check.py [BOT_DIR]        (default: the current folder)

1. Static rules: every .py file is checked against the tournament rules.
2. Smoke test: two short games against bots/random_bot with the real clock (30+0.5).

Your submission is just `bot.py` plus your own helper .py files. When BOT_DIR is this kit's
folder (or your clone of the starter repo), the kit's own files (check.py, play.py, bots/,
harness/, README.md, requirements.txt, __pycache__/, vendor/, .git, venv/ ...) are ignored: the check runs on a temporary copy without them.

Exit code: 0 pass, 1 fail, 2 usage error.
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from harness.rules import check_submission  # noqa: E402
import play  # noqa: E402

KIT = os.path.dirname(os.path.abspath(__file__))
KIT_FILES = frozenset({"check.py", "play.py", "bots", "harness", "README.md", "requirements.txt",
                       "__pycache__", "vendor",
                       # a git clone of the starter repo, and local tooling
                       ".git", ".gitignore", ".gitattributes", ".venv", "venv", ".vscode",
                       ".idea", ".DS_Store"})
SLOW_MOVE = 5.0
REMINDER = "The tournament runs Python 3.12 in a sandbox: no network, no file writes, 512 MB, 1 CPU."


def _same(a: str, b: str) -> bool:
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def copy_submission(src: str, dst: str) -> None:
    """Copy the submission files to dst, leaving out kit files and Python's cache.

    __pycache__ is left out everywhere because running play.py creates it; delete it from your
    folder before you zip the submission.
    """
    at_kit_root = _same(src, KIT)

    def ignore(directory: str, names: list[str]) -> list[str]:
        skip = {n for n in names if n == "__pycache__"}
        if at_kit_root and _same(directory, src):
            skip |= {n for n in names if n in KIT_FILES}
        return list(skip)

    shutil.copytree(src, dst, ignore=ignore, symlinks=True, dirs_exist_ok=True)


def _has_pycache(src: str) -> bool:
    at_kit_root = _same(src, KIT)
    for root, dirs, _ in os.walk(src):
        if at_kit_root and _same(root, src):
            dirs[:] = [d for d in dirs if d not in KIT_FILES]
        if "__pycache__" in dirs:
            return True
    return False


def print_findings(findings) -> None:
    by_file: dict[str, list] = {}
    for f in findings:
        by_file.setdefault(f.path, []).append(f)
    for path, items in by_file.items():
        print(path)
        for f in sorted(items, key=lambda f: f.line):
            where = f"{path}:{f.line}" if f.line else path
            print(f"  {where}: {f.message}")
            print(f"      hint: {f.hint}")


def verdict(ok: bool) -> str:
    word = "PASS" if ok else "FAIL"
    mark = "✅" if ok else "❌"
    try:
        (word + " " + mark).encode(sys.stdout.encoding or "ascii")
        return f"{word} {mark}"
    except (UnicodeEncodeError, LookupError):
        return word


def smoke_test(sub_dir: str) -> bool:
    random_dir = os.path.join(KIT, "bots", "random_bot")
    if not os.path.isfile(os.path.join(random_dir, "bot.py")):
        print(f"check.py: error: {random_dir} is missing; re-download the kit.", file=sys.stderr)
        return False
    ok = True
    # (submission plays white?, opening)
    for game_no, (sub_white, opening) in enumerate([(True, 0), (False, 10)], start=1):
        wd, bd = (sub_dir, random_dir) if sub_white else (random_dir, sub_dir)
        wn, bn = ("your bot", "random_bot") if sub_white else ("random_bot", "your bot")
        out = play.run_game(wd, bd, wn, bn, opening=opening, base=30.0, inc=0.5, ply_cap=40,
                            pace=0.0, round_no=game_no)
        mine = play.WHITE if sub_white else play.BLACK
        for line in play.describe(out, game_no, wn):
            print(line)
        print("  your bot played Black" if not sub_white else "  your bot played White")
        times = play.think_times(out, mine)
        if times:
            print(f"  your move times: slowest {max(times):.2f}s, average "
                  f"{sum(times) / len(times):.3f}s over {len(times)} moves")
            if max(times) > SLOW_MOVE:
                print(f"  WARNING: your slowest move took over {SLOW_MOVE:g}s.")
        if out.termination in play.LOSS_REASONS or out.termination == "aborted":
            ok = False
            print(f"  -> game {game_no} FAILED: {out.termination.replace('_', ' ')}")
    return ok


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) > 1 or (argv and argv[0] in ("-h", "--help")):
        print(__doc__)
        return 0 if argv and argv[0] in ("-h", "--help") else 2
    bot_dir = argv[0] if argv else "."
    if not os.path.isdir(bot_dir):
        print(f"check.py: error: {bot_dir} is not a folder", file=sys.stderr)
        return 2
    has_pycache = _has_pycache(bot_dir)
    with tempfile.TemporaryDirectory(prefix="arena_check_") as tmp:
        sub = os.path.join(tmp, "submission")
        copy_submission(bot_dir, sub)
        print(f"Checking {os.path.abspath(bot_dir)}")
        print("Step 1: static rules")
        findings = check_submission(sub)
        if findings:
            print_findings(findings)
            print(f"{len(findings)} problem(s) found; no games were played.")
            ok = False
        else:
            print("  no problems found")
            print("Step 2: smoke test (2 games vs random_bot, 30+0.5, 40 plies max)")
            try:
                ok = smoke_test(sub)
            except KeyboardInterrupt:
                print("\nInterrupted; bot processes stopped.", file=sys.stderr)
                return 130
    print(verdict(ok))
    print(REMINDER)
    if has_pycache:
        print("Note: your folder has a __pycache__ folder (created when bots run). "
              "Delete it before you zip your submission.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
