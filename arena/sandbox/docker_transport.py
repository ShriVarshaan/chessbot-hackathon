"""DockerTransport: one hardened container per bot per game (PROTOCOL §6, PLAN 2.2).

Snapshot permissions: the container runs as uid 10001 and sees the snapshot through a read-only
bind mount at /bot. On Linux the mount keeps host permissions, so the CALLER must make every
snapshot dir world-readable before use (`chmod -R a+rX <snapshot>`); the parent directories
don't matter. Docker Desktop on Windows ignores host modes.

Fault attribution (T01 hand-off, T07a review ruling 2): start() ends by sending the supervisor
`{"t":"ping","id":0}` and waiting up to `infra_start_timeout` (default 60 s) for the pong. The
bot child is only spawned at `hello`, which the referee sends after start() returns, so:
  - no pong (docker can't run, image missing, daemon error, name conflict, PID 1 refusing to
    start because hardening failed, a very slow boot) -> InfraError: aborted and replayed;
  - pong received -> the container is up, and everything after it (exit, crash, OOM, SIGTERM
    to PID 1, timeouts) is the bot's. The bot's startup budget covers only its own import.
Nothing a bot controls produces InfraError (play_game's own ping ids start at 1).

Identity: every container carries a random `arena.nonce` label, and its name ends with the
nonce's first 8 hex digits, so a replay never collides with a leftover of an earlier attempt
(whose `docker run` may still have been in flight when its worker was killed). After the pong, start()
resolves the container ID by that label; kill() and `rm -f` act on that ID, never on the name,
so a renamed container, or a stale one holding our name, is never confused with ours.

Cleanup: close() always ends with `docker rm -f` of our container and confirms it is gone
(`transport.removed`). If it can't confirm, it raises InfraError and the caller must not reuse
the CPU slot before `sweep()`. sweep() is the only other removal path, and it is scoped to the
`arena.managed=1` label.
"""
from __future__ import annotations

import os
import re
import stat
import subprocess
import sys
import time
import uuid

from harness.transport import ExitInfo, InfraError, SubprocessTransport

BOT_UID = "10001:10001"
DOCKER_TIMEOUT = 30.0          # seconds for one docker CLI call (inspect, rm, ps)
REMOVE_TRIES = 3
INFRA_START_TIMEOUT = 60.0     # seconds for docker to bring the container up (pong to id 0)
STARTUP_PING = {"t": "ping", "id": 0}
_NAME_BAD = re.compile(r"[^A-Za-z0-9_.-]+")
_COLORS = {"white": "w", "w": "w", "black": "b", "b": "b"}


def _clean(text: str, limit: int) -> str:
    return _NAME_BAD.sub("-", str(text)).strip("-.")[:limit].strip("-.") or "x"


def container_name(run_id: str, game_id: str, color: str) -> str:
    """`arena-<run8>-<game_id>-<w|b>`, restricted to Docker's name charset."""
    if color not in _COLORS:
        raise ValueError(f"color must be white/black/w/b, got {color!r}")
    return f"arena-{_clean(run_id, 8)}-{_clean(game_id, 64)}-{_COLORS[color]}"


def _label_value(what: str, value: str) -> str:
    value = str(value)
    if not value or len(value) > 200 or any(not ch.isprintable() for ch in value):
        raise ValueError(f"{what} must be 1-200 printable characters, got {value!r}")
    return value


def _not_world_readable(root: str) -> str | None:
    """First path under `root` that uid 10001 couldn't read (POSIX modes), else None.

    Uses lstat and skips symlinks: inside the container they resolve in the container's own
    filesystem (dangling, a host path, a loop: all harmless there), so their host targets are
    none of our business and must never turn into an abort. Docker Desktop on Windows doesn't
    map host modes, so nothing is checked there. Raises OSError for the caller to report.
    """
    if sys.platform == "win32":
        return None

    def fail(exc: OSError) -> None:
        raise exc

    if stat.S_IMODE(os.lstat(root).st_mode) & 0o005 != 0o005:
        return root
    for dirpath, dirnames, filenames in os.walk(root, onerror=fail):   # never follows links
        for name in dirnames + filenames:
            path = os.path.join(dirpath, name)
            st = os.lstat(path)
            if stat.S_ISLNK(st.st_mode):
                continue
            need = 0o005 if stat.S_ISDIR(st.st_mode) else 0o004
            if st.st_mode & need != need:
                return path
    return None


def _session_kwargs() -> dict:
    """Own session / process group: a Ctrl+C in the terminal never reaches docker CLI calls."""
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def _docker(docker_cmd: str, *args: str, timeout: float = DOCKER_TIMEOUT):
    """Run one docker CLI call. Returns CompletedProcess, or None if it couldn't run at all."""
    try:
        return subprocess.run([docker_cmd, *args], stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=timeout,
                              **_session_kwargs())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def sweep(run_id: str | None = None, docker_cmd: str = "docker",
          game_id: str | None = None) -> list[str]:
    """Force-remove every container labelled arena.managed=1 (and arena.run=<run_id>, and
    arena.game=<game_id>, if given; game_id requires run_id).

    The only bulk cleanup path. Never prunes and never touches unlabelled containers: the
    selection is the label filter, and removal goes by the container IDs it returned. Returns
    the names it removed, once a second `ps` confirmed NOTHING is left under the filter; raises
    InfraError if Docker can't be queried, the confirmation fails, or anything remains. Without run_id it removes EVERY arena container on the
    machine (a live tournament's too): use it only at startup/resume.
    """
    args = ["ps", "-a", "--filter", "label=arena.managed=1"]
    if game_id is not None and run_id is None:
        raise ValueError("sweep(game_id=...) needs run_id too")
    if run_id is not None:
        args += ["--filter", f"label=arena.run={_label_value('run_id', run_id)}"]
    if game_id is not None:
        args += ["--filter", f"label=arena.game={_label_value('game_id', game_id)}"]
    listed = _docker(docker_cmd, *args, "--format", "{{.ID}} {{.Names}}")
    if listed is None or listed.returncode != 0:
        raise InfraError(f"docker ps failed: {(listed.stderr if listed else '').strip()[:300]}")
    found = dict(line.split(" ", 1) for line in listed.stdout.splitlines() if " " in line)
    if not found:
        return []
    rm = _docker(docker_cmd, "rm", "-f", *found)
    left = _docker(docker_cmd, *args, "--format", "{{.ID}} {{.Names}}")
    if left is None or left.returncode != 0:
        raise InfraError(f"sweep could not confirm removal of {sorted(found.values())}")
    remaining = [line.split(" ", 1)[-1] for line in left.stdout.splitlines() if line.strip()]
    if remaining:   # rm failed for some, or new ones appeared under the filter: not clean
        why = (rm.stderr.strip()[:300] if rm is not None else "docker rm did not run")
        raise InfraError(f"sweep left {sorted(remaining)} ({why or 'no error text'})")
    return sorted(found.values())


class DockerTransport(SubprocessTransport):
    """`docker run -i` of the bot image; the protocol is the container's stdin/stdout.

    Reuses SubprocessTransport's reader thread, stderr drain, recv and pre-write `t_send` stamp
    (R1, R5); overrides start (snapshot check, startup ping, container ID), kill (`docker kill`
    of the verified ID) and close (inspect, `rm -f` of the ID, confirm).
    """

    SUPERVISOR_ARGS: tuple[str, ...] = ("--require-nondumpable",)

    def __init__(self, snapshot_dir: str, cpu: int, run_id: str, game_id: str, color: str,
                 image: str, docker_cmd: str = "docker",
                 infra_start_timeout: float = INFRA_START_TIMEOUT):
        if not isinstance(cpu, int) or isinstance(cpu, bool) or cpu < 0:
            raise ValueError(f"cpu must be a non-negative int, got {cpu!r}")
        snapshot = os.path.abspath(snapshot_dir)
        _drive, rest = os.path.splitdrive(snapshot)
        if ":" in rest or "," in snapshot or "\n" in snapshot:
            raise ValueError(f"snapshot path not usable in -v: {snapshot!r}")
        self.snapshot_dir = snapshot
        self.cpu = cpu
        self.run_id = _label_value("run_id", run_id)
        self.game_id = _label_value("game_id", game_id)
        self.color = _COLORS[color]
        self.image = image
        self.docker_cmd = docker_cmd
        self.infra_start_timeout = infra_start_timeout
        self.nonce = uuid.uuid4().hex
        self.name = f"{container_name(run_id, game_id, color)}-{self.nonce[:8]}"
        self.container_id: str | None = None   # set once start() verified our container
        self.removed = False                    # True once close() confirmed it is gone
        self._killer: subprocess.Popen | None = None
        super().__init__(self.docker_run_args())

    def docker_run_args(self) -> list[str]:
        return [
            self.docker_cmd, "run", "-i", "--pull=never",
            "--name", self.name,
            "--label", "arena.managed=1",
            "--label", f"arena.run={self.run_id}",
            "--label", f"arena.game={self.game_id}",
            "--label", f"arena.color={self.color}",
            "--label", f"arena.nonce={self.nonce}",
            "--network=none", "--ipc=none",
            "--memory=512m", "--memory-swap=512m",
            "--cpus=1", f"--cpuset-cpus={self.cpu}",
            "--pids-limit=2",
            "--read-only",
            "--tmpfs", "/tmp:rw,size=16m,noexec,nosuid,nodev",
            "--cap-drop=ALL", "--security-opt=no-new-privileges",
            "--user", BOT_UID,
            "--ulimit", "nofile=64:64",
            "--log-driver=none", "--stop-timeout=1",
            "-v", f"{self.snapshot_dir}:/bot:ro",
            self.image, *self.SUPERVISOR_ARGS,
        ]

    # -- Transport -------------------------------------------------------------------------
    def start(self) -> None:
        """Launch the container; return once its supervisor answered the startup ping.

        Raises InfraError for anything that prevents that: none of it is the bot's doing.
        """
        try:
            if not os.path.isdir(self.snapshot_dir):
                # `-v` would create an empty root-owned dir: a fake bot "startup failure".
                raise InfraError(f"snapshot dir missing: {self.snapshot_dir}")
            unreadable = _not_world_readable(self.snapshot_dir)
        except OSError as exc:
            raise InfraError(f"cannot check snapshot {self.snapshot_dir}: {exc}") from exc
        if unreadable:
            raise InfraError(f"snapshot not world-readable (chmod -R a+rX): {unreadable}")
        super().start()   # own session/process group; InfraError if the CLI can't be spawned
        self.send(STARTUP_PING)
        r = self.recv(self.infra_start_timeout)
        if r.msg != {"t": "pong", "id": 0}:
            if r.error == "eof":
                self._wait_client(1.0)   # let the stderr drain collect docker's message
            code = self.proc.returncode if self.proc is not None else None
            why = self.stderr_text().strip()[-500:] or "no output from docker"
            raise InfraError(f"container {self.name} did not answer the startup ping "
                             f"({r.error or 'unexpected reply'}; docker exit code {code}): {why}")
        self.container_id = self._ours_id()
        if self.container_id is None:
            raise InfraError(f"container {self.name} answered but can't be found by its nonce")

    def kill(self) -> None:
        """`docker kill` our container by its verified ID; fire-and-forget, never waits."""
        if self.container_id is None or self._killer is not None:
            return
        try:
            self._killer = subprocess.Popen(
                [self.docker_cmd, "kill", self.container_id], stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **_session_kwargs())
        except (OSError, ValueError, subprocess.SubprocessError):
            pass

    def close(self) -> ExitInfo:
        """Close stdin, wait <=2 s, inspect exit code/OOM, `rm -f` the ID, confirm gone."""
        if self._exit is not None and self.removed:
            return self._exit
        if self.proc is None:                  # docker was never started: nothing can exist
            self.removed = True
            self._exit = ExitInfo(None, False, "")
            return self._exit
        client = ExitInfo(None, False, "")
        state = None
        try:
            if self._exit is None:
                client = super().close()       # stdin, <=2 s wait, then kill the CLI group
            else:
                client = self._exit
            state = self._inspect_exit()
        finally:
            self._remove()                     # always, even if the steps above failed
            if self._killer is not None:
                try:
                    self._killer.wait(timeout=DOCKER_TIMEOUT)
                except subprocess.SubprocessError:
                    self._killer.kill()
                    self._killer.wait()
        if state is not None:
            self._exit = ExitInfo(state[0], state[1], client.stderr_tail)
        else:
            self._exit = ExitInfo(client.exit_code, False, client.stderr_tail)
        if not self.removed:
            raise InfraError(f"could not confirm removal of container {self.name}; sweep it")
        return self._exit

    # -- helpers ---------------------------------------------------------------------------
    def _ours_exists(self) -> str | bool | None:
        """Our container's full ID if it exists, False if not, None if docker didn't answer."""
        out = _docker(self.docker_cmd, "ps", "-a", "-q", "--no-trunc",
                      "--filter", f"label=arena.nonce={self.nonce}")
        if out is None or out.returncode != 0:
            return None
        ids = out.stdout.split()
        return ids[0] if ids else False

    def _ours_id(self) -> str | None:
        found = self._ours_exists()
        return found if isinstance(found, str) else None

    def _inspect_exit(self) -> tuple[int | None, bool] | None:
        target = self.container_id or self._ours_id()
        if target is None:
            return None
        out = _docker(self.docker_cmd, "inspect", "--type", "container", "--format",
                      '{{index .Config.Labels "arena.nonce"}}|{{.State.Running}}|'
                      '{{.State.ExitCode}}|{{.State.OOMKilled}}', target)
        if out is None or out.returncode != 0:
            return None
        fields = out.stdout.strip().split("|")
        if len(fields) != 4 or fields[0] != self.nonce:
            return None
        _nonce, running, code, oom = fields
        return (None if running == "true" else int(code)), oom == "true"

    def _remove(self) -> None:
        """`rm -f` our container by ID (never a same-named stranger) until `ps` confirms it."""
        found: str | bool | None = self.container_id or self._ours_exists()
        for _ in range(REMOVE_TRIES):
            if found is False:
                self.removed = True
                return
            if isinstance(found, str):
                _docker(self.docker_cmd, "rm", "-f", found)
            else:
                time.sleep(0.2)            # docker didn't answer; try again
            found = self._ours_exists()
        self.removed = found is False

    def _wait_client(self, timeout: float) -> None:
        try:
            self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            pass
        for thread in self._threads:
            thread.join(timeout=0.2)
