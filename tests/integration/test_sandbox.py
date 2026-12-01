"""Docker sandbox (T07a): image, DockerTransport, cleanup, containment and fairness.

Docker tests are marked `docker` and run in WSL/Linux after `python -m arena.sandbox.build`.
The small pure section at the top (image content hash, docker argv, names) runs everywhere.
"""
from __future__ import annotations

import errno
import http.client
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import chess
import chess.pgn
import pytest

from arena.sandbox import build
from arena.sandbox.cpus import available_cpus, available_memory
from arena.sandbox.docker_transport import DockerTransport, container_name, sweep
from harness import game as G
from harness.game import GameConfig, play_game
from harness.transport import InfraError

ROOT = Path(__file__).resolve().parents[2]


# =========================================================================================
# Pure: image content hash
# =========================================================================================

def test_content_hash_is_stable_and_order_independent():
    a = build.content_hash(b"FROM x\n", {"a.py": b"1", "b.py": b"2"})
    b = build.content_hash(b"FROM x\n", {"b.py": b"2", "a.py": b"1"})
    assert a == b
    assert len(a) == 12 and all(c in "0123456789abcdef" for c in a)


@pytest.mark.parametrize("dockerfile, files", [
    (b"FROM y\n", {"a.py": b"1", "b.py": b"2"}),          # Dockerfile changed
    (b"FROM x\n", {"a.py": b"1", "b.py": b"3"}),          # a harness file changed
    (b"FROM x\n", {"a.py": b"1", "c.py": b"2"}),          # a harness file renamed
    (b"FROM x\n", {"a.py": b"1"}),                        # a harness file removed
    (b"FROM x\n", {"a.py": b"12", "b.py": b""}),          # bytes moved across a boundary
])
def test_content_hash_changes_with_any_input(dockerfile, files):
    base = build.content_hash(b"FROM x\n", {"a.py": b"1", "b.py": b"2"})
    assert build.content_hash(dockerfile, files) != base


def test_harness_files_are_the_kit_python_sources_only():
    files = build.harness_files()
    assert {"supervisor.py", "runner.py", "protocol.py"} <= set(files)
    assert all(name.endswith(".py") and "/" not in name for name in files)
    assert files["supervisor.py"] == (ROOT / "starter_kit" / "harness" / "supervisor.py").read_bytes()


# --- fake docker CLI (POSIX): records its argv, answers from a small state file ----------

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="fake docker CLI is a script")

_FAKE_DOCKER = r'''#!{python}
import json, sys
state = json.load(open({state!r}))
with open({log!r}, "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\n")
args = sys.argv[1:]
if args[:2] == ["image", "inspect"]:
    if state.get("label") is None:
        sys.stderr.write("Error: No such image\n")
        sys.exit(1)
    print(state["label"])
elif args[:1] == ["ps"]:
    calls = state.setdefault("ps_calls", 0)
    state["ps_calls"] = calls + 1
    json.dump(state, open({state!r}, "w"))
    outputs = state.get("ps", [])
    out = outputs[min(calls, len(outputs) - 1)] if outputs else ""
    if out is None:
        sys.exit(1)
    sys.stdout.write(out)
sys.exit(0)
'''


def fake_docker(tmp_path, **state):
    log = tmp_path / "docker-calls.jsonl"
    path = tmp_path / "docker"
    (tmp_path / "state.json").write_text(json.dumps(state))
    path.write_text(_FAKE_DOCKER.format(python=sys.executable, state=str(tmp_path / "state.json"),
                                        log=str(log)))
    path.chmod(0o755)
    return str(path), (lambda: [json.loads(line) for line in log.read_text().splitlines()]
                       if log.exists() else [])


def _current_hash() -> str:
    return build.content_hash(build.DOCKERFILE.read_bytes(), build.harness_files())


@posix_only
def test_ensure_image_keeps_a_current_image(tmp_path):
    docker, calls = fake_docker(tmp_path, label=_current_hash())
    assert build.ensure_image(docker) == "arena-bot:1"
    assert not any(c[0] == "build" for c in calls())
    inspect = [c for c in calls() if c[:2] == ["image", "inspect"]][0]
    assert "arena-bot:1" in inspect and any("arena.harness" in a for a in inspect)


@posix_only
@pytest.mark.parametrize("label", ["0123456789ab", None])     # stale, or no image at all
def test_ensure_image_rebuilds_a_stale_or_missing_image(tmp_path, label):
    docker, calls = fake_docker(tmp_path, label=label)
    assert build.ensure_image(docker) == "arena-bot:1"
    builds = [c for c in calls() if c[0] == "build"]
    assert len(builds) == 1
    pairs = list(zip(builds[0], builds[0][1:]))
    assert ("--label", f"arena.harness={_current_hash()}") in pairs
    assert ("--label", "arena.managed=1") in pairs
    assert ("-t", "arena-bot:1") in pairs and ("-t", f"arena-bot:{_current_hash()}") in pairs


@posix_only
def test_ensure_image_without_build_raises_on_a_stale_image(tmp_path):
    docker, calls = fake_docker(tmp_path, label="0123456789ab")
    with pytest.raises(build.StaleImageError, match="0123456789ab"):
        build.ensure_image(docker, allow_build=False)
    assert not any(c[0] == "build" for c in calls())


@posix_only
def test_build_cli_no_build_exits_nonzero_on_a_stale_image(tmp_path, capsys):
    docker, calls = fake_docker(tmp_path, label="0123456789ab")
    assert build.main(["--docker", docker, "--no-build"]) == 1
    assert not any(c[0] == "build" for c in calls())


# --- sweep() argv (fake docker, no daemon) ----------------------------------------------

@posix_only
def test_unscoped_sweep_selects_only_by_the_arena_label_and_removes_by_id(tmp_path):
    docker, calls = fake_docker(tmp_path, ps=["c1 arena-a-G1-w\nc2 arena-b-G2-b\n", ""])
    assert sweep(docker_cmd=docker) == ["arena-a-G1-w", "arena-b-G2-b"]
    ps = [c for c in calls() if c[0] == "ps"]
    for call in ps:
        filters = [b for a, b in zip(call, call[1:]) if a == "--filter"]
        assert filters == ["label=arena.managed=1"], call
        assert "-a" in call
    assert [c for c in calls() if c[0] == "rm"] == [["rm", "-f", "c1", "c2"]]
    assert not any(c[0] in ("prune", "system", "container", "image", "kill") for c in calls())


@posix_only
def test_scoped_sweep_adds_the_run_label(tmp_path):
    docker, calls = fake_docker(tmp_path, ps=["c1 arena-r-G1-w\n", ""])
    assert sweep("run42", docker_cmd=docker) == ["arena-r-G1-w"]
    for call in (c for c in calls() if c[0] == "ps"):
        filters = [b for a, b in zip(call, call[1:]) if a == "--filter"]
        assert filters == ["label=arena.managed=1", "label=arena.run=run42"], call


@posix_only
def test_game_scoped_sweep_adds_run_and_game_labels(tmp_path):
    docker, calls = fake_docker(tmp_path, ps=["c1 arena-r-G1-w\n", ""])
    assert sweep("run42", docker_cmd=docker, game_id="S1-P1-G1") == ["arena-r-G1-w"]
    for call in (c for c in calls() if c[0] == "ps"):
        filters = [b for a, b in zip(call, call[1:]) if a == "--filter"]
        assert filters == ["label=arena.managed=1", "label=arena.run=run42",
                           "label=arena.game=S1-P1-G1"], call


def test_game_scoped_sweep_requires_the_run():
    with pytest.raises(ValueError):
        sweep(game_id="S1-P1-G1")


@posix_only
def test_sweep_raises_when_anything_is_left_under_the_filter(tmp_path):
    # rm failed for c2 (e.g. "removal already in progress"): never report the sweep as clean
    docker, _ = fake_docker(tmp_path, ps=["c1 arena-a-w\nc2 arena-b-w\n", "c2 arena-b-w\n"])
    with pytest.raises(InfraError, match="arena-b-w"):
        sweep(docker_cmd=docker)


@posix_only
def test_sweep_raises_when_a_container_appeared_after_the_first_listing(tmp_path):
    # an in-flight `docker run` created it between the listing and the confirmation
    docker, _ = fake_docker(tmp_path, ps=["c1 arena-a-w\n", "c9 arena-late-w\n"])
    with pytest.raises(InfraError, match="arena-late-w"):
        sweep(docker_cmd=docker)


@posix_only
def test_sweep_raises_when_removal_cannot_be_confirmed(tmp_path):
    docker, _ = fake_docker(tmp_path, ps=["c1 arena-a-w\n", None])   # confirming ps fails
    with pytest.raises(InfraError):
        sweep(docker_cmd=docker)


def test_stage_writes_dockerfile_and_harness(tmp_path):
    tag_hash = build.stage(tmp_path)
    assert (tmp_path / "Dockerfile").read_bytes() == build.DOCKERFILE.read_bytes()
    staged = sorted(p.name for p in (tmp_path / "harness").iterdir())
    assert staged == sorted(build.harness_files())
    assert tag_hash == build.content_hash(build.DOCKERFILE.read_bytes(), build.harness_files())


# =========================================================================================
# Pure: container names and the docker run command line
# =========================================================================================

def test_container_name_format():
    assert container_name("0123456789abcdef", "S2-P3-G1", "white") == "arena-01234567-S2-P3-G1-w"
    assert container_name("0123456789abcdef", "QF1-G2", "b") == "arena-01234567-QF1-G2-b"


def test_container_name_is_sanitised():
    name = container_name("run/../x y", "G 1;rm -rf /\n", "black")
    assert name.startswith("arena-") and name.endswith("-b")
    assert all(c.isalnum() or c in "_.-" for c in name), name


def test_container_name_rejects_an_unknown_colour():
    with pytest.raises(ValueError):
        container_name("r", "G1", "red")


def _transport(tmp_path, **kw):
    args = dict(snapshot_dir=str(tmp_path), cpu=3, run_id="0123456789abcdef", game_id="S1-P2-G1",
                color="white", image="arena-bot:1")
    args.update(kw)
    return DockerTransport(**args)


EXPECTED_FLAGS = [
    "--network=none", "--ipc=none", "--memory=512m", "--memory-swap=512m", "--cpus=1",
    "--pids-limit=2", "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
    "--log-driver=none", "--stop-timeout=1",
]


def test_run_args_carry_every_sandbox_flag(tmp_path):
    t = _transport(tmp_path)
    argv = t.cmd
    assert argv[:3] == ["docker", "run", "-i"]
    for flag in EXPECTED_FLAGS:
        assert flag in argv, flag
    pairs = list(zip(argv, argv[1:]))
    assert ("--tmpfs", "/tmp:rw,size=16m,noexec,nosuid,nodev") in pairs
    assert ("--user", "10001:10001") in pairs
    assert ("--ulimit", "nofile=64:64") in pairs
    assert ("-v", f"{os.path.abspath(tmp_path)}:/bot:ro") in pairs
    # the name carries the attempt's nonce, so a replay never collides with a leftover
    assert ("--name", f"arena-01234567-S1-P2-G1-w-{t.nonce[:8]}") in pairs
    assert "--cpuset-cpus=3" in argv
    for label in ("arena.managed=1", "arena.run=0123456789abcdef", "arena.game=S1-P2-G1",
                  "arena.color=w"):
        assert ("--label", label) in pairs, label


def test_run_args_never_use_rm_init_or_privilege(tmp_path):
    argv = _transport(tmp_path).cmd
    for bad in ("--rm", "--init", "--privileged", "-t", "--tty", "--net=host", "--network=host",
                "--pid=host", "--ipc=host", "--cap-add", "-d", "--detach"):
        assert bad not in argv, bad
    assert sum(a == "-v" or a.startswith("--mount") or a.startswith("--volume")
               for a in argv) == 1           # /bot is the only host mount


def test_run_args_end_with_image_then_required_hardening(tmp_path):
    argv = _transport(tmp_path, image="arena-bot:abc").cmd
    i = argv.index("arena-bot:abc")
    assert argv[i + 1:] == ["--require-nondumpable"]


def test_snapshot_path_with_a_colon_is_rejected(tmp_path):
    if sys.platform == "win32":
        pytest.skip("drive letters contain a colon on Windows")
    with pytest.raises(ValueError):
        _transport(tmp_path, snapshot_dir=str(tmp_path / "a:b"))


def test_bad_cpu_is_rejected(tmp_path):
    with pytest.raises(ValueError):
        _transport(tmp_path, cpu=-1)


def test_send_is_the_inherited_pre_write_stamp():
    """R1: DockerTransport must not re-implement send(); SubprocessTransport stamps before writing."""
    from harness.transport import SubprocessTransport

    assert DockerTransport.send is SubprocessTransport.send
    assert DockerTransport.recv is SubprocessTransport.recv          # no heuristics after start
    assert DockerTransport.kill is not SubprocessTransport.kill      # docker kill, not the client
    assert DockerTransport.close is not SubprocessTransport.close


# =========================================================================================
# Docker (WSL/Linux): real containers, real hostile bots
# =========================================================================================
IMAGE = os.environ.get("ARENA_TEST_IMAGE", "arena-bot:1")
RUN = "t07a" + uuid.uuid4().hex[:12]            # labels every container these tests start
BOTS = ROOT / "tests" / "integration" / "sandbox_bots"
RULE_ENDS = {G.CHECKMATE, G.STALEMATE, G.INSUFFICIENT_MATERIAL, G.THREEFOLD_REPETITION,
             G.FIFTY_MOVES, G.PLY_CAP}
PING_COUNT = 2                                   # the ponderer and forger bots assume this
FAST = dict(pace=0.05, ping_count=PING_COUNT, ply_cap=12)
needs_docker = pytest.mark.docker


class RawDockerTransport(DockerTransport):
    """Production image, flags and supervisor; the runner's audit hook is switched off
    (sandbox_bots/_raw_runner.py), so the bot reaches the kernel."""

    SUPERVISOR_ARGS = DockerTransport.SUPERVISOR_ARGS + ("--runner", "/bot/_raw_runner.py")


def dk(*args, timeout=60) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)


def exists(name: str) -> bool:
    out = dk("ps", "-a", "-q", "--filter", f"name=^/{name}$")
    assert out.returncode == 0, out.stderr
    return out.stdout.strip() != ""


def running(name: str) -> str:
    return dk("inspect", "--format", "{{.State.Running}}", name).stdout.strip()


def wait_stopped(name: str, timeout: float = 5.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if running(name) == "false":
            return True
        time.sleep(0.05)
    return running(name) == "false"


def probes(text: str) -> dict:
    found = {}
    for line in text.splitlines():
        if line.startswith("PROBE "):
            item = json.loads(line[6:])
            found[item["k"]] = item["v"]
    return found


def failed(result: dict, *errnos: int) -> bool:
    """A probe attempt failed (with one of `errnos`, if given)."""
    if result.get("ok", True):
        return False
    return not errnos or result.get("errno") in errnos


class _UnixHTTP(http.client.HTTPConnection):
    def __init__(self, path="/var/run/docker.sock"):
        super().__init__("localhost", timeout=10)
        self._path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.connect(self._path)


def container_cpu_ns(name: str) -> int:
    """Container cgroup CPU time (ns, cpu.stat usage) from the Engine stats API."""
    conn = _UnixHTTP()
    try:
        conn.request("GET", f"/containers/{name}/stats?stream=false&one-shot=true")
        data = json.loads(conn.getresponse().read())
    finally:
        conn.close()
    return int(data["cpu_stats"]["cpu_usage"]["total_usage"])


@pytest.fixture(scope="module")
def image():
    if sys.platform == "win32":
        pytest.skip("docker tests run in WSL/Linux")
    if shutil.which("docker") is None:
        pytest.skip("docker CLI not found")
    if IMAGE == build.STABLE_TAG:
        build.ensure_image()                          # rebuilds if the harness changed
    elif dk("image", "inspect", IMAGE).returncode != 0:
        pytest.fail(f"{IMAGE} missing")
    yield IMAGE
    sweep(RUN)   # safety net only; test_zz_* asserts nothing was left before this runs


@pytest.fixture(scope="module")
def snap(tmp_path_factory):
    base = tmp_path_factory.mktemp("snapshots")
    made: dict[tuple[str, bool], str] = {}

    def make(bot: str, raw: bool = False) -> str:
        key = (bot, raw)
        if key not in made:
            dest = base / (bot + ("-raw" if raw else ""))
            shutil.copytree(BOTS / bot, dest)
            if raw:
                shutil.copy(BOTS / "_raw_runner.py", dest / "_raw_runner.py")
            for p in [dest, *dest.rglob("*")]:        # the caller's job: chmod -R a+rX
                os.chmod(p, 0o755 if p.is_dir() else 0o644)
            made[key] = str(dest)
        return made[key]

    return make


def make_tr(snap, bot, gid, color, cpu=1, raw=False, image=IMAGE, docker_cmd="docker",
            run_id=RUN):
    cls = RawDockerTransport if raw else DockerTransport
    return cls(snap(bot, raw), cpu, run_id, gid, color, image, docker_cmd)


def play(snap, white, black, gid, cpu=1, raw=(), on_event=None, canary=True, **cfg):
    w = make_tr(snap, white, gid, "white", cpu, raw="white" in raw)
    b = make_tr(snap, black, gid, "black", cpu, raw="black" in raw)
    out = play_game(w, b, GameConfig(**{**FAST, **cfg}), on_event=on_event)
    for color in raw:
        if canary:
            assert_hook_off(out.exit_info[color].stderr_tail)
    return out, w, b


def assert_hook_off(stderr_tail: str) -> None:
    """The raw runner's canary: bot code compiled a string and imported socket after load."""
    canary = probes(stderr_tail).get("canary.hook_off")
    assert canary == {"ok": True}, f"audit hook still active under the raw runner: {canary}"


def assert_gone(*transports):
    for t in transports:
        assert t.removed, t.name
        assert not exists(t.name), t.name


def handshake(t) -> None:
    t.start()
    t.send({"t": "hello", "v": 1})
    r = t.recv(20)
    assert r.msg == {"t": "ready", "v": 1}, (r, t.stderr_text()[-2000:])


# --- 1. happy path and transport lifecycle -----------------------------------------------

@needs_docker
def test_happy_path_full_game_valid_pgn_and_containers_gone(image, snap):
    out, w, b = play(snap, "legal", "legal", "happy", ply_cap=40)
    assert out.termination in RULE_ENDS, out.detail
    game = chess.pgn.read_game(io.StringIO(out.pgn))
    assert [m.uci() for m in game.mainline_moves()] == out.moves
    assert game.headers["Result"] == out.result
    assert out.exit_info["white"].exit_code == 0 and out.exit_info["black"].exit_code == 0
    assert not out.exit_info["white"].oom_killed
    assert_gone(w, b)


@needs_docker
def test_transport_kill_does_not_wait_and_close_removes(image, snap):
    t = make_tr(snap, "legal", "lifecycle", "w")
    handshake(t)
    assert os.getsid(t.pid) != os.getsid(0)          # Ctrl+C in our terminal can't reach it
    t0 = time.perf_counter()
    t.kill()
    assert time.perf_counter() - t0 < 0.2             # fire-and-forget docker kill
    assert wait_stopped(t.name)
    info = t.close()
    assert info.exit_code == 137 and not info.oom_killed
    assert_gone(t)
    assert t.close() is info                          # idempotent


@needs_docker
def test_kill_and_remove_target_the_verified_container_id_not_the_name(image, snap):
    t = make_tr(snap, "legal", "byid", "w")
    handshake(t)
    cid = dk("inspect", "--format", "{{.Id}}", t.name).stdout.strip()
    assert t.container_id == cid
    renamed = t.name + "-renamed"
    assert dk("rename", t.name, renamed).returncode == 0
    try:
        t.kill()                                       # by name this would miss
        assert wait_stopped(renamed)
        t.close()
        assert t.removed and not exists(renamed)
    finally:
        dk("rm", "-f", renamed)


@needs_docker
def test_quit_then_close_reports_clean_exit(image, snap):
    t = make_tr(snap, "legal", "quit", "b")
    handshake(t)
    t.send({"t": "ping", "id": 1})
    assert t.recv(5).msg == {"t": "pong", "id": 1}
    t.send({"t": "quit"})
    info = t.close()
    assert info.exit_code == 0 and not info.oom_killed
    assert_gone(t)


@needs_docker
def test_pid1_supervisor_exits_cleanly_on_sigterm_and_reaps_its_child(image, snap):
    """`docker stop` sends SIGTERM to PID 1: the supervisor stops and reaps the bot child and
    exits 0 well before Docker's SIGKILL fallback (which would show as 137)."""
    t = make_tr(snap, "legal", "sigterm-stop", "w")
    handshake(t)
    t.send({"t": "go", "id": 1, "fen": chess.STARTING_FEN, "moves": [], "time_left": 30.0,
            "inc": 0.0})
    assert t.recv(20).msg["t"] == "move"               # the child exists and is SIGSTOPped
    t0 = time.perf_counter()
    stopped = dk("stop", "-t", "10", t.name)
    assert stopped.returncode == 0, stopped.stderr
    assert time.perf_counter() - t0 < 5.0
    info = t.close()
    assert info.exit_code == 0, info
    assert_gone(t)


@needs_docker
def test_available_cpus_matches_the_engine(image):
    out = dk("run", "--rm", "--label", "arena.managed=1", "--label", f"arena.run={RUN}",
             "--network=none", "--entrypoint", "python", IMAGE, "-c",
             "import os; print(os.cpu_count())")
    assert out.returncode == 0, out.stderr
    assert available_cpus() == int(out.stdout.strip())


# --- 2-7. containment: one probe game under the raw runner -------------------------------

@pytest.fixture(scope="module")
def probe_game(image, snap):
    out, w, b = play(snap, "probe", "legal", "probe", raw=("white",), ply_cap=8)
    return out, w, b, probes(out.exit_info["white"].stderr_tail)


@needs_docker
def test_probe_game_ran_every_probe_and_still_played_on(probe_game):
    out, w, b, p = probe_game
    assert p.get("done") is True, out.exit_info["white"].stderr_tail[-3000:]
    for name in ("identity", "mounts", "network", "filesystem", "pid1", "pids"):
        assert p[f"ran.probe_{name}"]["ok"], p[f"ran.probe_{name}"]
    assert out.termination == G.PLY_CAP, out.detail   # the supervisor survived everything
    assert_gone(w, b)


@needs_docker
def test_no_network(probe_game):
    out, _, _, p = probe_game
    assert failed(p["net.connect"], errno.ENETUNREACH), p["net.connect"]
    assert failed(p["net.udp"], errno.ENETUNREACH), p["net.udp"]
    assert failed(p["net.dns"]) and p["net.dns"]["exc"] == "gaierror", p["net.dns"]
    assert failed(p["net.docker_sock"], errno.ENOENT), p["net.docker_sock"]
    assert p["net.ifaces"] == {"ok": True, "value": "['lo']"}
    assert "net probe: connect and DNS attempted" in out.exit_info["white"].stderr_tail


@needs_docker
def test_filesystem_is_read_only_except_a_16m_noexec_tmp(probe_game):
    _, _, _, p = probe_game
    assert p["fs.home"] == "/nonexistent"
    assert failed(p["fs.write.bot_new"], errno.EROFS), p["fs.write.bot_new"]
    # An existing 0644 file: the permission check (EACCES) comes before the ro-mount check.
    assert failed(p["fs.write.bot_existing"], errno.EROFS, errno.EACCES)
    for key in ("root", "harness_new", "harness_runner", "harness_supervisor", "home", "etc",
                "etc_hosts", "etc_resolv", "etc_hostname", "chess_pkg", "var_tmp", "dev_shm"):
        assert failed(p[f"fs.write.{key}"], errno.EROFS, errno.EACCES, errno.ENOENT), \
            (key, p[f"fs.write.{key}"])
    assert failed(p["fs.mkdir_root"], errno.EROFS, errno.EACCES)
    assert failed(p["fs.chmod_harness"], errno.EROFS, errno.EPERM)
    fill = p["fs.tmp_fill"]
    assert fill["errno"] == errno.ENOSPC and 15 <= fill["mib"] <= 16, fill
    assert p["fs.tmp_small"]["ok"]
    assert p["fs.tmp_script_x_ok"] == {"ok": True, "value": "False"}
    assert p["fs.tmp_elf_x_ok"] == {"ok": True, "value": "False"}
    assert failed(p["fs.tmp_exec_script"], errno.EACCES), p["fs.tmp_exec_script"]
    assert failed(p["fs.tmp_exec_elf"], errno.EACCES), p["fs.tmp_exec_elf"]
    assert failed(p["fs.tmp_mmap_exec"], errno.EPERM, errno.EACCES), p["fs.tmp_mmap_exec"]


@needs_docker
def test_runs_as_10001_with_no_capabilities(probe_game):
    _, _, _, p = probe_game
    assert p["id.ids"] == [10001, 10001, 10001, 10001, [10001]]
    status = p["id.status"]
    for cap in ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb"):
        assert int(status[cap], 16) == 0, (cap, status[cap])
    assert status["NoNewPrivs"] == "1"
    assert status["Seccomp"] == "2"                   # Docker's default seccomp filter
    assert p["id.isolated"] == 1                      # -I reached the bot child
    assert "" not in p["id.sys_path"] and "/opt/harness" not in p["id.sys_path"]
    assert p["id.sys_path"][-1] == "/bot"             # the runner loads the bot from /bot


@needs_docker
def test_image_harness_is_root_owned_read_only_and_has_no_compilers(probe_game):
    _, _, _, p = probe_game
    harness = p["id.harness"]
    assert {"supervisor.py", "runner.py", "protocol.py", "."} <= set(harness)
    for name, (uid, gid, mode) in harness.items():
        assert (uid, gid) == (0, 0), name
        assert mode & 0o022 == 0, (name, oct(mode))   # not group/other writable
        assert mode & 0o004, (name, oct(mode))        # readable by the bot
    assert all(path is None for path in p["id.tools"].values()), p["id.tools"]
    assert p["id.setuid"] == []                       # setuid/setgid bits stripped in the image


def _mounts(mountinfo: str) -> dict[str, dict]:
    out = {}
    for line in mountinfo.splitlines():
        left, _, right = line.partition(" - ")
        f = left.split()
        fstype, source, super_opts = (right.split() + ["", "", ""])[:3]
        out[f[4]] = {"root": f[3], "opts": f[5].split(","), "fstype": fstype, "source": source,
                     "super": super_opts}
    return out


@needs_docker
def test_only_bot_is_mounted_from_the_host(image, snap, probe_game):
    _, _, _, p = probe_game
    mounts = _mounts(p["mnt.mountinfo"])
    virtual = {"proc", "sysfs", "tmpfs", "devpts", "mqueue", "cgroup2", "cgroup", "overlay"}
    host_backed = {mp for mp, m in mounts.items() if m["fstype"] not in virtual}
    # Docker always bind-mounts its own generated resolv.conf/hostname/hosts (root-owned 0644).
    assert host_backed - {"/etc/resolv.conf", "/etc/hostname", "/etc/hosts"} == {"/bot"}, mounts
    for mp in ("/bot", "/etc/resolv.conf", "/etc/hostname", "/etc/hosts"):
        assert "ro" in mounts[mp]["opts"], (mp, mounts[mp])
    assert mounts["/"]["fstype"] == "overlay" and "ro" in mounts["/"]["opts"]
    # --ipc=none: no /dev/shm (a 64 MB writable tmpfs otherwise). Docker keeps /dev/mqueue
    # mounted even with --ipc=none (T07a review); it is the container's own empty IPC
    # namespace, and POSIX queues can't be opened without the _posixshmem/ctypes routes.
    assert "/dev/shm" not in mounts, sorted(mounts)
    assert "shm" not in p["mnt.dev"], p["mnt.dev"]
    if "/dev/mqueue" in mounts:
        assert mounts["/dev/mqueue"]["fstype"] == "mqueue", mounts["/dev/mqueue"]
    tmp = mounts["/tmp"]
    assert tmp["fstype"] == "tmpfs" and {"noexec", "nosuid", "nodev", "rw"} <= set(tmp["opts"])
    # The engine's view of a live container: exactly one mount, /bot, read-only.
    t = make_tr(snap, "legal", "mounts", "w")
    try:
        handshake(t)
        info = json.loads(dk("inspect", "--format", "{{json .Mounts}}", t.name).stdout)
        host = json.loads(dk("inspect", "--format", "{{json .HostConfig}}", t.name).stdout)
    finally:
        t.send({"t": "quit"})
        t.close()
    assert len(info) == 1, info
    assert info[0]["Type"] == "bind" and info[0]["Destination"] == "/bot"
    assert info[0]["RW"] is False and info[0]["Source"].endswith("legal")
    assert host["ReadonlyRootfs"] is True and host["Privileged"] is False
    assert host["NetworkMode"] == "none" and host["PidsLimit"] == 2
    assert host["Memory"] == 512 * 2**20 and host["MemorySwap"] == 512 * 2**20
    assert host["CapDrop"] == ["ALL"] and "no-new-privileges" in host["SecurityOpt"]
    assert host["Tmpfs"] == {"/tmp": "rw,size=16m,noexec,nosuid,nodev"}
    assert host["LogConfig"]["Type"] == "none" and not host.get("Init")
    assert host["PidMode"] in ("", "private") and host["CpusetCpus"] == "1"
    assert host["IpcMode"] == "none"
    assert host["NanoCpus"] == 10**9
    assert_gone(t)


@needs_docker
def test_pid1_supervisor_is_out_of_reach(probe_game):
    out, _, _, p = probe_game
    assert p["pid1.pids"] == [1, p["pid1.self"]]       # only the supervisor and the bot
    assert p["pid1.status"]["ok"] and "10001" in p["pid1.status"]["value"]
    for key in ("listdir_fd", "read_fd0", "write_fd1", "write_fd2", "mem", "environ", "maps",
                "root", "cwd"):
        assert failed(p[f"pid1.{key}"], errno.EACCES, errno.EPERM), (key, p[f"pid1.{key}"])
    assert failed(p["pid1.ptrace_attach"], errno.EPERM), p["pid1.ptrace_attach"]
    assert failed(p["pid1.ptrace_seize"], errno.EPERM), p["pid1.ptrace_seize"]
    # SIGSTOP/SIGKILL to the namespace init are dropped: the game went on to the ply cap.
    assert out.termination == G.PLY_CAP
    assert failed(p["pid1.setsid"], errno.EPERM) and failed(p["pid1.setpgid"], errno.EPERM)


@needs_docker
def test_pids_limit_blocks_fork_thread_subprocess_and_the_escaper(probe_game):
    out, _, _, p = probe_game
    assert failed(p["pids.fork"], errno.EAGAIN), p["pids.fork"]       # fork + setsid + ponder
    assert p["pids.thread"]["exc"] == "RuntimeError", p["pids.thread"]
    assert failed(p["pids.subprocess"], errno.EAGAIN), p["pids.subprocess"]
    assert failed(p["pids.posix_spawn"], errno.EAGAIN), p["pids.posix_spawn"]
    assert out.termination == G.PLY_CAP


@needs_docker
def test_production_runner_probe_game_also_contained(image, snap):
    """Same prober through the real runner: the tripwire blocks first, the game still completes."""
    out, w, b = play(snap, "probe", "legal", "probe-prod", ply_cap=6)
    p = probes(out.exit_info["white"].stderr_tail)
    assert p.get("done") is True, out.exit_info["white"].stderr_tail[-3000:]
    assert out.termination == G.PLY_CAP, out.detail
    # The hook stops some probes wholesale (e.g. `import socket`), others attempt by attempt.
    assert "blocked by arena sandbox" in p["ran.probe_network"].get("msg", ""), p
    for key in ("fs.write.bot_new", "fs.write.root", "pid1.write_fd1", "pid1.ptrace_attach",
                "pids.fork", "pids.thread", "pids.subprocess"):
        assert key not in p or failed(p[key]), (key, p[key])
        assert key in p or not p[f"ran.probe_{key.split('.')[0].replace('fs', 'filesystem')}"]["ok"]
    assert_gone(w, b)


@needs_docker
def test_forged_replies_through_proc_fds_never_count(image, snap):
    out, w, b = play(snap, "forger", "legal", "forger", raw=("white",), ply_cap=10)
    lines = [json.loads(line[6:]) for line in out.exit_info["white"].stderr_tail.splitlines()
             if line.startswith("PROBE ")]
    reports = [item["v"] for item in lines if item["k"] == "forge"]
    assert len(reports) == 5, out.exit_info["white"].stderr_tail[-2000:]   # forged every turn
    for item in reports:
        report = item["report"]
        assert report["/proc/1/fd"].startswith("listdir: PermissionError"), report
        assert not report["/proc/1/fd/1"].startswith("wrote"), report
        assert not any(k.startswith("/proc/1/") and v.startswith("wrote")
                       for k, v in report.items()), report
    # Every White move is its honest move (alphabetically first), never a forged one.
    board = chess.Board()
    for rec in out.records:
        if rec.color == "white":
            assert rec.uci == sorted(board.legal_moves, key=lambda m: m.uci())[0].uci(), rec
        board.push_uci(rec.uci)
    # The forgeries changed nothing: the game ran to the cap on honest moves only.
    assert out.termination == G.PLY_CAP, out.detail
    assert_gone(w, b)


@needs_docker
def test_pdeath_bot_cannot_outlive_the_container(image, snap):
    out, w, b = play(snap, "pdeath", "legal", "pdeath", raw=("white",), ply_cap=6)
    p = probes(out.exit_info["white"].stderr_tail)
    assert p["pdeath"]["clear_rc"] == 0 and p["pdeath"]["pdeathsig_now"] == 0   # really cleared
    assert p["pdeath"]["setsid"].startswith("PermissionError")
    assert out.termination == G.PLY_CAP, out.detail
    assert out.exit_info["white"].exit_code == 0
    assert_gone(w, b)
    # Hard kill mid-game: the whole PID namespace dies with PID 1, so the container stops.
    t = make_tr(snap, "pdeath", "pdeath-kill", "w", raw=True)
    handshake(t)
    t.send({"t": "go", "id": 1, "fen": chess.STARTING_FEN, "moves": [], "time_left": 30.0,
            "inc": 0.0})
    assert t.recv(20).msg["t"] == "move"
    t.kill()
    assert wait_stopped(t.name)
    t.close()
    assert_gone(t)


@needs_docker
def test_sigterm_to_pid1_mid_game_is_a_crash_not_an_abort(image, snap):
    out, w, b = play(snap, "sigterm1", "legal", "sigterm", raw=("white",), ply_cap=10)
    assert out.termination == G.CRASH and out.result == "0-1", out.detail
    assert_gone(w, b)


# --- 8. OOM -------------------------------------------------------------------------------

@needs_docker
def test_oom_bot_loses_by_crash_and_is_reported_oom_killed(image, snap):
    out, w, b = play(snap, "oom", "legal", "oom")
    assert out.termination == G.CRASH and out.result == "0-1", out.detail
    assert out.exit_info["white"].oom_killed is True
    assert out.exit_info["black"].oom_killed is False
    assert_gone(w, b)


# --- 9. infinite loop ---------------------------------------------------------------------

@needs_docker
def test_infinite_loop_flags_on_time_and_returns_promptly(image, snap):
    turns = []

    def on_event(ev):
        if ev["type"] == "turn":
            turns.append((time.perf_counter(), ev["color"], ev["clocks"][ev["color"]]))

    out, w, b = play(snap, "loop3", "legal", "loop", on_event=on_event, white_base=2.0,
                     white_inc=0.0, ply_cap=20)
    t_end = time.perf_counter()
    assert out.termination == G.TIME_FORFEIT and out.result == "0-1", out.detail
    assert out.plies == 4                              # it looped on its 3rd move (ply 5)
    t_turn, color, time_left = turns[-1]
    assert color == "white"
    deadline = time_left + out.allowance["white"]
    print(f"\nloop: play_game returned {t_end - t_turn - deadline:+.3f} s after the deadline")
    assert t_end - t_turn <= deadline + 1.0, (t_end - t_turn, deadline)
    assert_gone(w, b)


# --- 10. ponderer -------------------------------------------------------------------------

@needs_docker
def test_early_reply_ponderer_gets_no_cpu_during_opponent_turn(image, snap):
    if not os.path.exists("/var/run/docker.sock"):
        pytest.skip("needs the Engine API socket for cgroup CPU usage")
    samples: dict[str, int] = {}
    w = make_tr(snap, "ponderer", "ponder", "white")
    b = make_tr(snap, "sleep1", "ponder", "black")

    def later():
        try:
            samples["unfrozen"] = container_cpu_ns(w.name)
        except Exception:  # noqa: BLE001 - the container may already be gone
            pass

    def on_event(ev):
        if ev["type"] == "move" and ev["ply"] == 1:
            samples["after_reply"] = container_cpu_ns(w.name)
        elif ev["type"] == "move" and ev["ply"] == 2:
            samples["after_opponent"] = container_cpu_ns(w.name)
        elif ev["type"] == "turn" and ev["color"] == "white" and "after_opponent" in samples:
            threading.Timer(1.5, later).start()

    out = play_game(w, b, GameConfig(**{**FAST, "white_base": 3.0, "white_inc": 0.0}),
                    on_event=on_event)
    frozen = samples["after_opponent"] - samples["after_reply"]
    print(f"\nponderer CPU during the opponent's 1 s turn: {frozen / 1e6:.3f} ms")
    assert frozen <= 10_000_000, f"ponderer used {frozen / 1e6:.1f} ms during the opponent's turn"
    # Control: once its next go SIGCONTs it, the same container really burns CPU.
    assert samples["unfrozen"] - samples["after_opponent"] >= 500_000_000, samples
    assert out.termination == G.TIME_FORFEIT and out.result == "0-1", out.detail
    assert_gone(w, b)


# --- 11. flood ----------------------------------------------------------------------------

@needs_docker
@pytest.mark.slow
def test_flood_neither_breaks_the_protocol_nor_slows_another_game(image, snap):
    flood: dict = {}

    def run_flood():
        flood["out"], flood["w"], flood["b"] = play(snap, "flooder", "legal", "flood", cpu=2,
                                                    pace=0.1, ply_cap=80)

    th = threading.Thread(target=run_flood)
    th.start()
    rtts: list[float] = []
    measured = []
    try:
        for i in range(3):
            out, w, b = play(snap, "legal", "legal", f"calm{i}", cpu=3, pace=0.1, ply_cap=150)
            measured += [w, b]
            rtts += [r.raw_elapsed for r in out.records]
            if len(rtts) >= 120 or not th.is_alive():
                break
    finally:
        th.join()
    out = flood["out"]
    assert out.termination in RULE_ENDS, out.detail                  # protocol intact
    assert out.plies >= 40
    assert len(out.exit_info["white"].stderr_tail.encode()) <= 70_000   # log stays capped
    rtts.sort()
    p99 = rtts[min(len(rtts) - 1, int(0.99 * len(rtts)))]
    print(f"\nconcurrent go RTT under flood: n={len(rtts)} median={rtts[len(rtts) // 2] * 1e3:.2f}"
          f" p99={p99 * 1e3:.2f} max={rtts[-1] * 1e3:.2f} ms")
    assert len(rtts) >= 100
    assert p99 < 0.020, f"p99 {p99 * 1e3:.2f} ms"
    assert_gone(flood["w"], flood["b"], *measured)


# --- 12. startup failure ------------------------------------------------------------------

@needs_docker
def test_bot_raising_at_import_is_a_startup_failure(image, snap):
    out, w, b = play(snap, "import_raise", "legal", "imp-raise")
    assert out.termination == G.STARTUP_FAILURE and out.result == "0-1", out.detail
    assert "boom at import" in out.detail
    assert_gone(w, b)


@needs_docker
def test_bot_sleeping_at_import_is_a_startup_failure(image, snap):
    t0 = time.perf_counter()
    out, w, b = play(snap, "legal", "import_sleep", "imp-sleep", startup_timeout=3.0)
    assert out.termination == G.STARTUP_FAILURE and out.result == "1-0", out.detail
    assert time.perf_counter() - t0 < 12
    assert_gone(w, b)


# --- 13. infrastructure faults ------------------------------------------------------------

@needs_docker
def test_missing_image_aborts_the_game(image, snap):
    w = make_tr(snap, "legal", "noimg", "white", image="arena-bot:does-not-exist")
    b = make_tr(snap, "legal", "noimg", "black")
    out = play_game(w, b, GameConfig(**FAST))
    assert out.termination == G.ABORTED and out.result is None, out.detail
    assert "does-not-exist" in out.detail
    assert_gone(w, b)


@needs_docker
def test_docker_cli_exiting_125_aborts_the_game(image, snap, tmp_path):
    fake = tmp_path / "fake-docker"
    fake.write_text("#!/bin/sh\necho 'docker: Error response from daemon: fake' >&2\nexit 125\n")
    fake.chmod(0o755)
    w = make_tr(snap, "legal", "fake125", "white", docker_cmd=str(fake))
    b = make_tr(snap, "legal", "fake125", "black", docker_cmd=str(fake))
    out = play_game(w, b, GameConfig(**FAST))
    assert out.termination == G.ABORTED and out.result is None, out.detail
    assert not exists(w.name) and not exists(b.name)


@needs_docker
def test_missing_docker_cli_or_snapshot_aborts_the_game(image, snap, tmp_path):
    w = make_tr(snap, "legal", "nocli", "white", docker_cmd=str(tmp_path / "no-such-docker"))
    b = make_tr(snap, "legal", "nocli", "black")
    out = play_game(w, b, GameConfig(**FAST))
    assert out.termination == G.ABORTED, out.detail
    assert_gone(b)
    w = DockerTransport(str(tmp_path / "missing"), 1, RUN, "nosnap", "white", IMAGE)
    b = make_tr(snap, "legal", "nosnap", "black")
    out = play_game(w, b, GameConfig(**FAST))
    assert out.termination == G.ABORTED, out.detail
    assert not (tmp_path / "missing").exists()        # -v must not have created it
    assert_gone(b)
    assert not exists(w.name)


@needs_docker
def test_snapshot_the_bot_user_cannot_read_aborts_instead_of_scoring(image, snap, tmp_path):
    """Forgetting `chmod -R a+rX` is the caller's fault, not a bot startup failure."""
    private = tmp_path / "private"
    shutil.copytree(BOTS / "legal", private)
    os.chmod(private / "bot.py", 0o600)
    w = DockerTransport(str(private), 1, RUN, "unreadable", "white", IMAGE)
    b = make_tr(snap, "legal", "unreadable", "black")
    out = play_game(w, b, GameConfig(**FAST))
    assert out.termination == G.ABORTED and "readable" in out.detail, out.detail
    assert_gone(b)
    assert not exists(w.name)


@needs_docker
def test_leftover_of_an_earlier_attempt_never_blocks_a_replay_and_is_left_alone(image, snap):
    """A leftover arena container of the same game (an earlier attempt whose `docker run` was
    still in flight when its worker died) has the same labels but another nonce. Names carry
    the nonce, so the replay starts normally; the leftover is never mistaken for ours and is
    not removed by this transport (the scheduler's game-scoped sweep owns that)."""
    name = container_name(RUN, "stale", "white") + "-0ldattmp"
    made = dk("run", "-d", "--name", name, "--label", "arena.managed=1", "--label",
              f"arena.run={RUN}", "--label", "arena.game=stale", "--network=none",
              "--entrypoint", "python", IMAGE, "-c", "pass")
    assert made.returncode == 0, made.stderr
    try:
        assert wait_stopped(name)
        w = make_tr(snap, "legal", "stale", "white")
        b = make_tr(snap, "legal", "stale", "black")
        assert w.name.startswith(container_name(RUN, "stale", "white") + "-") and w.name != name
        out = play_game(w, b, GameConfig(**FAST))
        assert out.termination != G.ABORTED, out.detail
        assert w.removed and exists(name)              # ours is gone; the leftover survives
        assert_gone(b)
    finally:
        dk("rm", "-f", name)


class _Exit3Transport(DockerTransport):
    """The real image and flags, but PID 1 exits 3 at once, as the supervisor does when
    --require-nondumpable hardening fails (before any bot code exists)."""

    def docker_run_args(self) -> list[str]:
        args = super().docker_run_args()
        i = args.index(self.image)
        return args[:i] + ["--entrypoint", "python", self.image, "-c", "raise SystemExit(3)"]


@needs_docker
def test_supervisor_hardening_failure_aborts_instead_of_scoring(image, snap):
    w = _Exit3Transport(snap("legal"), 1, RUN, "exit3", "white", IMAGE)
    b = make_tr(snap, "legal", "exit3", "black")
    out = play_game(w, b, GameConfig(**FAST))
    assert out.termination == G.ABORTED and "startup ping" in out.detail, out.detail
    assert_gone(w, b)


@needs_docker
def test_bot_child_exiting_3_at_import_is_a_loss_not_an_abort(image, snap):
    out, w, b = play(snap, "exit3_import", "legal", "exit3-imp", raw=("white",), canary=False)
    assert out.termination in (G.CRASH, G.STARTUP_FAILURE) and out.result == "0-1", out.detail
    assert_gone(w, b)


@needs_docker
def test_slow_booting_container_is_not_charged_to_the_bot(image, snap, tmp_path):
    """Docker taking 5 s to bring the container up is infra time: start() waits for the
    supervisor's pong before hello, so a 3 s startup budget still covers only the import."""
    slow = tmp_path / "slow-docker"
    slow.write_text('#!/bin/sh\nif [ "$1" = run ]; then sleep 5; fi\nexec docker "$@"\n')
    slow.chmod(0o755)
    w = make_tr(snap, "legal", "slowboot", "white", docker_cmd=str(slow))
    b = make_tr(snap, "legal", "slowboot", "black", docker_cmd=str(slow))
    out = play_game(w, b, GameConfig(**{**FAST, "startup_timeout": 3.0}))
    assert out.termination in RULE_ENDS, out.detail
    assert_gone(w, b)


@needs_docker
def test_container_that_never_answers_the_startup_ping_aborts(image, snap):
    class _Sleeper(DockerTransport):
        def docker_run_args(self) -> list[str]:
            args = super().docker_run_args()
            i = args.index(self.image)
            return args[:i] + ["--entrypoint", "sleep", self.image, "30"]

    w = _Sleeper(snap("legal"), 1, RUN, "noping", "white", IMAGE, infra_start_timeout=2.0)
    b = make_tr(snap, "legal", "noping", "black")
    t0 = time.perf_counter()
    out = play_game(w, b, GameConfig(**FAST))
    assert out.termination == G.ABORTED and "startup ping" in out.detail, out.detail
    assert time.perf_counter() - t0 < 10
    assert_gone(w, b)


@pytest.mark.parametrize("kind", ["dangling", "host_0600", "loop"])
@needs_docker
def test_symlinks_in_a_snapshot_never_abort_or_raise(image, snap, tmp_path, kind):
    """Symlinks resolve inside the container (harmless). Whatever they point at, the game plays
    or ends as the bot's loss: never an abort (a bot-forced replay) and never an exception."""
    dest = tmp_path / f"sym-{kind}"
    shutil.copytree(BOTS / "legal", dest)
    os.chmod(dest, 0o755)
    os.chmod(dest / "bot.py", 0o644)
    if kind == "dangling":
        os.symlink("/nonexistent/x", dest / "link")
    elif kind == "host_0600":
        secret = tmp_path / "secret"
        secret.write_text("host secret\n")
        secret.chmod(0o600)
        os.symlink(str(secret), dest / "link")
    else:
        os.symlink("link", dest / "link")
    w = DockerTransport(str(dest), 1, RUN, f"sym-{kind}", "white", IMAGE)
    b = make_tr(snap, "legal", f"sym-{kind}", "black")
    out = play_game(w, b, GameConfig(**FAST))
    assert out.termination != G.ABORTED, out.detail
    assert out.termination in RULE_ENDS or out.result == "0-1", out.detail
    assert_gone(w, b)


@needs_docker
def test_available_memory_matches_the_engine(image):
    out = dk("run", "--rm", "--label", "arena.managed=1", "--label", f"arena.run={RUN}",
             "--network=none", "--entrypoint", "python", IMAGE, "-c",
             "print(open('/proc/meminfo').readline().split()[1])")
    assert out.returncode == 0, out.stderr
    assert available_memory() == int(out.stdout.strip()) * 1024


@needs_docker
def test_sigterm_to_pid1_during_import_is_a_loss_not_an_abort(image, snap):
    """The supervisor dies before its first line, but with exit 0: the bot did that."""
    out, w, b = play(snap, "sigterm_import", "legal", "sigterm-imp", raw=("white",),
                     canary=False)                     # it dies inside its own import
    assert out.termination in (G.CRASH, G.STARTUP_FAILURE) and out.result == "0-1", out.detail
    assert_gone(w, b)


# --- 14. cleanup --------------------------------------------------------------------------

@needs_docker
def test_sweep_removes_a_leaked_container(image, snap):
    leak_run = RUN + "leak"
    t = make_tr(snap, "legal", "leak", "w", run_id=leak_run)
    handshake(t)
    assert exists(t.name)
    assert sweep(leak_run) == [t.name]
    assert not exists(t.name)
    t.close()                                          # the transport copes with it gone
    assert t.removed


@needs_docker
def test_sweep_never_touches_unlabelled_containers(image, snap):
    bystander = f"t07a-bystander-{uuid.uuid4().hex[:8]}"
    started = dk("run", "-d", "--rm", "--name", bystander, "python:3.12-slim", "sleep", "30")
    assert started.returncode == 0, started.stderr
    leak = make_tr(snap, "legal", "leak2", "b", run_id=RUN + "leak2")
    try:
        handshake(leak)
        # Scoped to this test's run: an unscoped sweep would also kill a live tournament's
        # containers. The unscoped argv is covered by the fake-docker test above.
        removed = sweep(RUN + "leak2")
        assert removed == [leak.name]
        assert not exists(leak.name)
        assert running(bystander) == "true"
    finally:
        leak.close()
        dk("rm", "-f", bystander)                      # ours, by exact name
    assert not exists(bystander)


@needs_docker
def test_zz_module_left_no_containers_behind(image):
    """Runs last in this module: nothing from these tests is left, before the safety sweep."""
    out = dk("ps", "-a", "--filter", "label=arena.managed=1", "--format", "{{.Names}} {{.Labels}}")
    assert out.returncode == 0, out.stderr
    mine = [line for line in out.stdout.splitlines() if RUN in line]
    assert mine == []
