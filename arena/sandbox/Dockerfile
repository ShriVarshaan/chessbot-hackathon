# syntax=docker/dockerfile:1
# Hardened bot image (PLAN 2.2). Built by `python -m arena.sandbox.build`, which stages this
# file plus starter_kit/harness/*.py into a private build context and tags the result
# arena-bot:<content-hash> and arena-bot:1. Run it only through DockerTransport (its flags are
# part of the boundary: --read-only, --user 10001:10001, --cap-drop=ALL, --pids-limit=2, ...).
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS runtime

LABEL arena.managed=1 \
      org.opencontainers.image.title="arena-bot" \
      org.opencontainers.image.description="chessbot-hackathon bot sandbox: supervisor PID 1 + untrusted bot child"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# chess is pure Python (no compiler needed; the slim base ships none).
RUN pip install --no-cache-dir chess==1.11.2

# The bot user: no home, no shell, no capabilities (dropped at run time).
RUN groupadd --system --gid 10001 bot \
 && useradd --system --uid 10001 --gid 10001 --no-create-home \
        --home-dir /nonexistent --shell /usr/sbin/nologin bot

# The trusted harness: root-owned, read-only to everyone else, outside /bot. Modes are set
# explicitly because a context staged from Windows/drvfs can carry 0777.
COPY harness/ /opt/harness/
RUN chown -R root:root /opt/harness \
 && chmod -R u=rwX,go=rX /opt/harness \
 && find / -xdev -type f \( -perm -4000 -o -perm -2000 \) -exec chmod a-s {} +

WORKDIR /bot
USER 10001:10001

# supervisor.py is PID 1 (no --init): non-dumpable, reaps its one child, exits on SIGTERM.
# -I: no cwd/script dir/user site on sys.path, no PYTHON* env; passed through to the child.
ENTRYPOINT ["python", "-I", "/opt/harness/supervisor.py", "--bot", "/bot", "--runner", "/opt/harness/runner.py"]
CMD ["--require-nondumpable"]
