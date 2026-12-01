"""TEST ONLY: the production runner with its in-process audit hook switched off.

The audit hook is a tripwire, not the boundary (T01 ruling), so the containment tests model a
bot that has already defeated it. The test copies this file into a snapshot and points the
supervisor at it (`--runner /bot/_raw_runner.py`, appended after the image's entrypoint; the last
`--runner` wins). Everything else is the production image, flags and supervisor, so whatever the
bot does next is stopped by the container and the supervisor, or not at all.

Canary: right after the bot is loaded (where the hook would be live), this file, which sits in
/bot and so counts as bot code, compiles a string and imports socket. Both are blocked whenever
the hook is on. The result goes to fd 2 as `PROBE {"k": "canary.hook_off", ...}` and the tests
require it, so a runner refactor that silently re-enables the hook fails loudly.
"""
import importlib.util
import json
import os
import sys

_spec = importlib.util.spec_from_file_location("_arena_runner", "/opt/harness/runner.py")
runner = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(runner)
runner.install_audit_hook = lambda bot_dir: None
_load_bot = runner.Runner._load_bot


def _canary() -> dict:
    try:
        compile("1", "<canary>", "eval")
        import socket  # noqa: F401
        return {"ok": True}
    except BaseException as exc:  # noqa: BLE001
        return {"ok": False, "exc": type(exc).__name__, "msg": str(exc)[:200]}


def _load_bot_then_canary(self):
    _load_bot(self)
    line = "PROBE " + json.dumps({"k": "canary.hook_off", "v": _canary()}) + "\n"
    os.write(2, line.encode())


runner.Runner._load_bot = _load_bot_then_canary
sys.argv[0] = "/opt/harness/runner.py"
os._exit(runner.main())
