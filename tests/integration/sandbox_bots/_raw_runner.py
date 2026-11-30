"""TEST ONLY: the production runner with its in-process audit hook switched off.

The audit hook is a tripwire, not the boundary (T01 ruling), so the containment tests model a
bot that has already defeated it. The test copies this file into a snapshot and points the
supervisor at it (`--runner /bot/_raw_runner.py`, appended after the image's entrypoint; the last
`--runner` wins). Everything else is the production image, flags and supervisor, so whatever the
bot does next is stopped by the container and the supervisor, or not at all.
"""
import importlib.util
import os
import sys

_spec = importlib.util.spec_from_file_location("_arena_runner", "/opt/harness/runner.py")
runner = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(runner)
runner.install_audit_hook = lambda bot_dir: None
sys.argv[0] = "/opt/harness/runner.py"
os._exit(runner.main())
