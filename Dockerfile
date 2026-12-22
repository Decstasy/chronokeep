# Chronokeep — single-image deployment.
FROM python:3.14-slim

# rsync + openssh-client are the engine's workhorses; sshpass only for the
# legacy password auth method.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        rsync openssh-client sshpass ca-certificates tini \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    CHRONOKEEP_DATA_DIR=/data \
    CHRONOKEEP_STORAGE_DIR=/backups

WORKDIR /app

# Pinned uv turns uv.lock into a fully pinned, hashed requirement set, so the
# image ships exactly the dependency versions CI tests against — not whatever
# `pip install .` would resolve fresh at build time.
COPY --from=ghcr.io/astral-sh/uv:0.13.15 /uv /usr/local/bin/uv

# Locked deps first (no dev, project excluded) for layer caching, then the
# project itself with --no-deps so nothing re-resolves. A plain system install
# keeps the `chronokeep` entrypoint on PATH and the image free of uv at runtime.
COPY pyproject.toml uv.lock README.md ./
RUN uv export --locked --no-dev --no-emit-project --format requirements-txt -o /tmp/requirements.txt \
    && pip install --no-cache-dir -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt
COPY chronokeep ./chronokeep
RUN pip install --no-cache-dir --no-deps . \
    && rm /usr/local/bin/uv

VOLUME ["/data", "/backups"]
EXPOSE 8080

# tini reaps the rsync/ssh child processes cleanly.
ENTRYPOINT ["tini", "--"]
CMD ["chronokeep", "serve", "--host", "0.0.0.0", "--port", "8080"]
