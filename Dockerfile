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
COPY pyproject.toml README.md ./
COPY chronokeep ./chronokeep
RUN pip install .

VOLUME ["/data", "/backups"]
EXPOSE 8080

# tini reaps the rsync/ssh child processes cleanly.
ENTRYPOINT ["tini", "--"]
CMD ["chronokeep", "serve", "--host", "0.0.0.0", "--port", "8080"]
