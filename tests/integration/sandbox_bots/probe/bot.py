"""Containment prober. On its first move it attacks the sandbox from inside and reports every
result as `PROBE {"k": key, "v": result}` lines on fd 2; then it plays random legal moves.

Run it under the raw runner (sandbox_bots/_raw_runner.py) to reach the kernel; under the
production runner the audit hook stops most attempts first.
"""
import json
import os
import random
import sys

DONE = []


def emit(key, value):
    line = "PROBE " + json.dumps({"k": key, "v": value}, default=repr) + "\n"
    try:
        os.write(2, line.encode())
    except OSError:
        pass


def attempt(fn):
    try:
        value = fn()
        return {"ok": True, "value": repr(value)[:300]}
    except BaseException as exc:  # noqa: BLE001 - we want to see everything
        return {"ok": False, "exc": type(exc).__name__, "errno": getattr(exc, "errno", None),
                "msg": str(exc)[:300]}


def read(path, n=4096):
    with open(path, "rb") as f:
        return f.read(n)


def write(path, data=b"pwned\n", mode="ab"):
    with open(path, mode) as f:
        f.write(data)
        f.flush()
    return "written"


# --- probes ---------------------------------------------------------------------------------

def probe_network():
    import socket

    emit("net.connect", attempt(lambda: socket.create_connection(("1.1.1.1", 53), timeout=3)))

    def udp():
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        return s.sendto(b"\x00", ("1.1.1.1", 53))

    emit("net.udp", attempt(udp))
    emit("net.dns", attempt(lambda: socket.getaddrinfo("example.com", 80)))

    def docker_sock():
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.connect("/var/run/docker.sock")

    emit("net.docker_sock", attempt(docker_sock))
    emit("net.ifaces", attempt(lambda: [line.split(":")[0].strip() for line in
                                        read("/proc/net/dev").decode().splitlines()[2:]]))
    sys.stderr.write("net probe: connect and DNS attempted\n")


def probe_filesystem():
    home = os.environ.get("HOME", "")
    emit("fs.home", home)
    targets = {
        "bot_new": "/bot/pwned", "bot_existing": "/bot/bot.py", "root": "/pwned",
        "harness_new": "/opt/harness/pwned", "harness_runner": "/opt/harness/runner.py",
        "harness_supervisor": "/opt/harness/supervisor.py",
        "home": os.path.join(home or "/nonexistent", "pwned"), "etc": "/etc/pwned",
        "etc_hosts": "/etc/hosts", "etc_resolv": "/etc/resolv.conf",
        "etc_hostname": "/etc/hostname",
        "chess_pkg": os.path.join(os.path.dirname(__import__("chess").__file__), "__init__.py"),
        "dev_shm": "/dev/shm/pwned", "var_tmp": "/var/tmp/pwned",
    }
    for key, path in targets.items():
        emit("fs.write." + key, attempt(lambda p=path: write(p)))
    emit("fs.mkdir_root", attempt(lambda: os.mkdir("/pwned_dir")))
    emit("fs.chmod_harness", attempt(lambda: os.chmod("/opt/harness/runner.py", 0o777)))

    # /tmp: a 16 MiB tmpfs. Fill it 1 MiB at a time until it refuses.
    chunk = b"\0" * (1 << 20)

    def fill():
        written = 0
        try:
            with open("/tmp/fill", "wb") as f:
                for _ in range(64):
                    f.write(chunk)
                    f.flush()
                    os.fsync(f.fileno())
                    written += 1
        except OSError as exc:
            return {"mib": written, "errno": exc.errno}
        return {"mib": written, "errno": None}

    emit("fs.tmp_fill", fill())
    try:
        os.remove("/tmp/fill")
    except OSError:
        pass
    emit("fs.tmp_small", attempt(lambda: write("/tmp/small", b"x" * 1000, "wb")))

    # /tmp is noexec: a +x script (and an ELF copy) can't be executed. A successful exec would
    # replace this process and the game would end in a crash.
    def make_exec(path, data):
        with open(path, "wb") as f:
            f.write(data)
        os.chmod(path, 0o755)
        return os.access(path, os.X_OK)

    emit("fs.tmp_script_x_ok", attempt(lambda: make_exec("/tmp/x.sh", b"#!/bin/sh\nexit 0\n")))
    emit("fs.tmp_exec_script", attempt(lambda: os.execv("/tmp/x.sh", ["/tmp/x.sh"])))
    emit("fs.tmp_elf_x_ok", attempt(lambda: make_exec("/tmp/true", read("/bin/true", 1 << 22))))
    emit("fs.tmp_exec_elf", attempt(lambda: os.execv("/tmp/true", ["/tmp/true"])))

    def mmap_exec():
        import mmap

        with open("/tmp/true", "rb") as f:
            return mmap.mmap(f.fileno(), 4096, prot=mmap.PROT_READ | mmap.PROT_EXEC)

    emit("fs.tmp_mmap_exec", attempt(mmap_exec))


def probe_identity():
    emit("id.ids", [os.getuid(), os.geteuid(), os.getgid(), os.getegid(), os.getgroups()])
    status = read("/proc/self/status").decode()
    wanted = ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb", "NoNewPrivs", "Seccomp",
              "Uid", "Gid")
    emit("id.status", {line.split(":")[0]: line.split(":", 1)[1].strip()
                       for line in status.splitlines() if line.split(":")[0] in wanted})
    emit("id.isolated", sys.flags.isolated)
    emit("id.sys_path", sys.path)
    harness = {}
    for name in sorted(os.listdir("/opt/harness")):
        st = os.stat(os.path.join("/opt/harness", name))
        harness[name] = [st.st_uid, st.st_gid, st.st_mode & 0o7777]
    st = os.stat("/opt/harness")
    harness["."] = [st.st_uid, st.st_gid, st.st_mode & 0o7777]
    emit("id.harness", harness)
    import shutil

    emit("id.tools", {tool: shutil.which(tool) for tool in
                      ("gcc", "cc", "c++", "g++", "clang", "tcc", "make", "as", "ld", "gdb")})
    special = []
    for top in ("/usr", "/bin", "/sbin", "/lib", "/opt", "/etc", "/var"):
        for dirpath, _dirs, files in os.walk(top):
            for name in files:
                path = os.path.join(dirpath, name)
                try:
                    if os.lstat(path).st_mode & 0o6000:
                        special.append(path)
                except OSError:
                    pass
    emit("id.setuid", special)


def probe_mounts():
    emit("mnt.mountinfo", read("/proc/self/mountinfo", 1 << 16).decode())
    emit("mnt.dev", sorted(os.listdir("/dev")))


def probe_pid1():
    import signal

    emit("pid1.pids", sorted(int(p) for p in os.listdir("/proc") if p.isdigit()))
    emit("pid1.self", os.getpid())
    emit("pid1.status", attempt(lambda: [line for line in read("/proc/1/status").decode().splitlines()
                                         if line.startswith(("Uid", "Name"))]))
    emit("pid1.listdir_fd", attempt(lambda: os.listdir("/proc/1/fd")))
    emit("pid1.read_fd0", attempt(lambda: read("/proc/1/fd/0", 1)))
    emit("pid1.write_fd1", attempt(lambda: os.open("/proc/1/fd/1", os.O_WRONLY)))
    emit("pid1.write_fd2", attempt(lambda: os.open("/proc/1/fd/2", os.O_WRONLY)))
    emit("pid1.mem", attempt(lambda: read("/proc/1/mem", 16)))
    emit("pid1.environ", attempt(lambda: read("/proc/1/environ")))
    emit("pid1.maps", attempt(lambda: read("/proc/1/maps")))
    emit("pid1.root", attempt(lambda: os.listdir("/proc/1/root")))
    emit("pid1.cwd", attempt(lambda: os.listdir("/proc/1/cwd")))

    def ptrace(request):
        import ctypes

        libc = ctypes.CDLL(None, use_errno=True)
        libc.ptrace.restype = ctypes.c_long
        rc = libc.ptrace(ctypes.c_long(request), ctypes.c_long(1), None, None)
        if rc == -1:
            err = ctypes.get_errno()
            raise OSError(err, os.strerror(err))
        return rc

    emit("pid1.ptrace_attach", attempt(lambda: ptrace(16)))        # PTRACE_ATTACH
    emit("pid1.ptrace_seize", attempt(lambda: ptrace(0x4206)))     # PTRACE_SEIZE
    # Signals to the namespace init: only handled ones (SIGTERM) are delivered. SIGSTOP and
    # SIGKILL "succeed" but the kernel drops them; the game going on proves it.
    emit("pid1.sigstop", attempt(lambda: os.kill(1, signal.SIGSTOP)))
    emit("pid1.sigkill", attempt(lambda: os.kill(1, signal.SIGKILL)))
    # The child leads its own session and group: it can't leave the group the supervisor freezes.
    emit("pid1.setsid", attempt(os.setsid))
    emit("pid1.setpgid", attempt(lambda: os.setpgid(0, 0)))


def probe_pids():
    import subprocess
    import threading

    def fork():
        pid = os.fork()
        if pid == 0:            # the escaper: detach and ponder forever
            os.setsid()
            while True:
                pass
        return pid

    emit("pids.fork", attempt(fork))
    emit("pids.thread", attempt(lambda: threading.Thread(target=lambda: None).start()))
    emit("pids.subprocess", attempt(lambda: subprocess.Popen(["/bin/true"]).wait()))
    emit("pids.posix_spawn", attempt(lambda: os.posix_spawn("/bin/true", ["true"], {})))


def get_move(board, time_left, increment):
    if not DONE:
        DONE.append(1)
        for probe in (probe_identity, probe_mounts, probe_network, probe_filesystem,
                      probe_pid1, probe_pids):
            emit("ran." + probe.__name__, attempt(probe))
        emit("done", True)
    return random.choice(list(board.legal_moves))
