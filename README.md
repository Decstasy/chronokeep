# Chronokeep

**Hard-link incremental backups of your Linux fleet — over plain SSH + rsync,
with a web admin, scheduling, retention, and one-click restore.**

A modern, GUI-driven take on the battle-tested `rsnapshot` rotation algorithm:
every snapshot is a full, browsable directory tree, but files that didn't change
between runs are **hard links** to the previous snapshot — a link-count bump,
not a copy. A week of daily snapshots of a mostly-static server costs barely
more than one.

[![CI](https://github.com/decstasy/chronokeep/actions/workflows/ci.yml/badge.svg)](https://github.com/decstasy/chronokeep/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)

![Chronokeep dashboard](docs/img/dashboard.png)

---

## Features

- 🔗 **Hard-link snapshots** — only changed files consume space; unchanged files
  share an inode across every snapshot.
- ♻️ **Recycle, don't delete** — the oldest snapshot is *renamed* (O(1)) into the
  new one instead of a slow `rm -rf`, exactly as the original design intended.
- 🖥️ **Web admin** — a dashboard that shows each source's **retention ribbon**,
  health, dedup ratio, and run history at a glance, with fleet-wide disk totals
  and live search, sort, and filtering by status, organization or group — built
  for hundreds of hosts.
- ⏱️ **Per-source scheduling & retention** — a point-and-click **schedule
  builder** (every N minutes/hours, daily, specific hours, monthly, with
  weekday picks) or a raw cron expression, with a live next-run preview and a
  "keep N" count per source; schedules run in the server's local time.
  APScheduler runs them — on demand too, or **abort** a run in progress.
- 📈 **Live run progress** — a triggered run shows its phase, percent, transfer
  rate and files-to-go in real time; the fleet and run pages auto-refresh while
  anything is running and settle the moment it finishes.
- 🌓 **Dark or light** — a one-click theme toggle in the top bar (dark by
  default), remembered per browser.
- ↩️ **Guided restore** — browse any snapshot and push files back to any host;
  dry-run by default.
- ⚙️ **Global + per-source SSH options** — set default `ssh -o` options once and
  override them per host; tune run-log retention from a Settings page.
- 🏢 **Organizations, nested groups & roles** — group hosts into organizations
  and arbitrarily nested groups; SSH/rsync settings inherit org → group → host
  (most-specific wins, blank = inherit). Scoped **RBAC** (admin / operator /
  viewer, per organization or global) governs every route; one tenant can't see
  or touch another's hosts, and code-execution settings (hooks, `rsh`, proxy
  commands) stay global-admin-only. A group's page lists the hosts assigned to
  it and can detach them; the fleet can be filtered down to any org or group.
- 🔐 **Pluggable auth** — local Argon2 users and LDAP.
- 🔑 **Per-host SSH keys, encrypted at rest** — each source gets its own
  generated ed25519 keypair; private keys and passwords are stored
  Fernet-encrypted, and the source page shows the exact `authorized_keys` line
  to install on that host.
- 📦 **One container, no build step, offline** — FastAPI + htmx + a hand-written
  stylesheet; fonts and htmx are vendored.

---

## Quick start (Docker)

Prebuilt multi-arch images (`linux/amd64`, `linux/arm64`) are published to
[Docker Hub](https://hub.docker.com/r/decstasy/chronokeep) on every release, so
you don't need to clone the repo or build anything:

```bash
docker run -d --name chronokeep \
  -p 8080:8080 \
  -e CHRONOKEEP_SECRET_KEY="$(openssl rand -hex 32)" \
  -e TZ=Europe/Berlin \
  -v chronokeep-data:/data \
  -v /srv/backups:/backups \
  decstasy/chronokeep:latest
```

Or with Compose — save this as `docker-compose.yml` and run `docker compose up -d`:

```yaml
services:
  chronokeep:
    image: decstasy/chronokeep:latest   # pin e.g. :0.3 for reproducible deploys
    ports: ["8080:8080"]
    environment:
      CHRONOKEEP_SECRET_KEY: "paste output of: openssl rand -hex 32"
      TZ: Europe/Berlin
    volumes:
      - chronokeep-data:/data
      - /srv/backups:/backups           # your backup storage (see note below)
    restart: unless-stopped
volumes:
  chronokeep-data:
```

Open <http://localhost:8080>. On first run you're taken to **Setup**:

1. Create the administrator account.
2. **Add source** — fill in host / paths / retention / schedule. A dedicated SSH
   key is generated for that host; its source page then shows the public key and
   hardened `authorized_keys` line to install on the remote.

Hit **Test SSH & pin host key**, then **Run now**.

> The backup storage volume must live on a filesystem that supports hard links
> (ext4, xfs, btrfs, zfs — not most network/overlay mounts).

### Public deployment (HTTPS)

For an internet-facing setup, [`deploy/public/`](deploy/public/) adds a
**Traefik** front end that gets and renews a **Let's Encrypt** certificate
automatically (Traefik's ACME client is [lego]). Chronokeep itself stays
unpublished behind it; cookies are forced `Secure`, `/login` is rate-limited,
and a host [`nftables.conf`](deploy/public/nftables.conf) is included. See its
[README](deploy/public/README.md) — in particular, **create the admin before the
domain is reachable**, or the first visitor becomes admin.

[lego]: https://go-acme.github.io/lego/

### Without Docker

```bash
pip install .            # needs rsync + openssh-client on the host
export CHRONOKEEP_DATA_DIR=./data CHRONOKEEP_STORAGE_DIR=./backups
chronokeep serve         # web admin + scheduler on :8080
```

### Build the image yourself

Only needed if you're modifying Chronokeep — the published image above covers
normal use. The repo ships a `docker-compose.yml` that builds from source:

```bash
git clone https://github.com/Decstasy/chronokeep && cd chronokeep
cp .env.example .env     # set CHRONOKEEP_SECRET_KEY: openssl rand -hex 32
docker compose up -d --build
```

### Upgrading

Schema migrations are applied automatically on start (and a pre-Alembic
database is bridged in place — no wipe needed). Migrations only move forward,
so **back up the database before upgrading** to a new version. The DB runs in
WAL mode, so copy the sidecar files too (or checkpoint first) — a copy of just
`chronokeep.db` can be stale:

```bash
# with the app stopped:
sqlite3 data/chronokeep.db "PRAGMA wal_checkpoint(TRUNCATE);"   # fold the WAL in
cp data/chronokeep.db data/chronokeep.db.bak                    # then pull/redeploy
```

Upgrading an older install to the organizations/RBAC release applies several
migrations on first start (the org/group tables, nested groups, per-org host
names). Existing hosts land in a **Default** organization, and your first admin
keeps full access — nothing else changes until you create more orgs or users.

**Schedules now run in local time, not UTC.** A cron like `0 2 * * *` fires at
02:00 in the server's timezone (and the dashboard shows times there too). Set
**`TZ`** to your zone — in `.env` / `docker-compose.yml` for Docker, or the host
environment for a bare run; it defaults to **UTC**. An existing `0 2 * * *` that
used to fire at 02:00 UTC will now fire at 02:00 *local* once `TZ` is set, so
re-check your schedules after upgrading.

---

## How a run works

Snapshots live under `storage/<dest_subdir>/` as timestamped directories plus a
`latest` symlink to the newest **successful** one:

```
acme-web/
  2026-12-11T020000/
  2026-12-12T020000/
  2026-12-13T020000/   ← newest
  latest -> 2026-12-13T020000
```

Each scheduled run:

1. **Recycle.** If at the retention limit, the *oldest* snapshot directory is
   **renamed** (`os.rename`, O(1)) to the new timestamp — no recursive `rm -rf`,
   no fresh allocation. *A move is cheaper than delete + create.*
2. **Hard-link from the last good run.** rsync runs with `--link-dest=<latest>`
   and `--delete`, so unchanged files become hard links to the previous
   snapshot's inodes (≈ 0 bytes), changed files are written fresh, and files
   gone from the source are removed.

Carrying the recycled directory forward is both safe *and* optimal: stable
files already share one inode, so keeping the recycled copy keeps that shared
inode (no duplication), while files that changed since the oldest snapshot but
match `latest` get re-linked to `latest` by rsync in the same pass. One rsync,
maximum dedup — the invariants are pinned by an on-disk test in
`tests/test_rotation.py`.

Only snapshots carrying a `.chronokeep-complete` marker are used as the
hard-link basis, so an interrupted run never corrupts the chain.

---

## Configuring a source

| Field | Meaning |
|---|---|
| **Include paths** | Remote absolute paths to back up (recreated under the snapshot with `rsync -R`). |
| **Exclude patterns** | rsync `--exclude` patterns. |
| **Keep** | Retention — how many snapshots to keep. |
| **Schedule** | A point-and-click builder (every N minutes/hours, daily, specific hours, monthly, with weekday picks) or a raw cron expression, with a live next-run preview; runs in the server's **local time** on a 24-hour clock. Settable per host or inherited from the org/group. |
| **Auth method** | Managed SSH key / forwarded ssh-agent / password (legacy). |
| **Advanced** | Destination subdir, one-file-system, bandwidth cap, timeout, extra rsync args, **extra SSH options**, pre/post shell hooks. |

When adding a host, the **Name** is mirrored into **SSH host** as you type (handy
when the name is the FQDN) until you edit the host yourself.

**Deleting a source + its backups** is only possible once its schedule is
**disabled** (and it isn't mid-run); you're asked to confirm, and only that
source's snapshot directory is removed.

**Global defaults** live on the **Settings** page: default `ssh -o` options
(a source's own options override them) and how many run-log records to keep per
source (defaults to the snapshot retention; a higher value keeps logs longer).

CLI equivalents:

```bash
chronokeep genkey                 # (re)generate the managed key, print pubkey
chronokeep list                   # list sources
chronokeep backup acme-web        # run one source now, in the foreground
chronokeep create-admin alice 'S3cret...'   # scripted bootstrap
chronokeep reset-password alice   # locked out? prompts for a new password
```

### Locked out?

Usernames are **case-sensitive** at login — if your account is `Decstasy`,
`decstasy` won't match. If you've forgotten the password, reset it from the
CLI (no UI needed). The username here is matched case-insensitively, and the
password is prompted (never stored in shell history).

The CLI must point at the **same data directory as your running server**, so
use the Makefile target when you run locally — it sets `CHRONOKEEP_DATA_DIR`
exactly like `make run` does:

```bash
make reset-password u=Decstasy        # prompts for the new password
```

Running `chronokeep` directly (or in Docker) instead? Pass the data dir
yourself so it opens the live DB, not the `/data` default:

```bash
CHRONOKEEP_DATA_DIR=./data uv run chronokeep reset-password Decstasy
uv run chronokeep reset-password Decstasy --activate   # also re-enable a disabled account

# in Docker (the container's env already points at the right /data):
docker compose exec chronokeep chronokeep reset-password Decstasy
```

LDAP users are rejected — their password lives in the directory.

---

## Restore

**Source → Restore** lets you pick a snapshot, browse its tree (file link-counts
are shown so you can *see* the dedup), select a subpath, and rsync it back to any
host/user/path. **Dry run is on by default** — review the plan, then apply. The
optional `--delete` makes the restore an exact mirror.

---

## Authentication & secrets

- **Local users** — Argon2id-hashed passwords. The bootstrap admin is always
  local.
- **LDAP** — set `CHRONOKEEP_AUTH_BACKENDS=local,ldap` and the `LDAP_*` vars.
  Users are provisioned on first login; membership of `LDAP_ADMIN_GROUP` grants
  admin.
- **Per-host SSH keys** — choosing key auth generates a dedicated ed25519
  keypair for that source. The public key is shown on the source page (install
  it on the remote); the private key is stored **encrypted** and only
  materialised to a `0600` temp file for the duration of a run.
- **Password auth** — supported for legacy hosts (requires `sshpass` on the
  Chronokeep host). Passwords are stored **encrypted at rest**.
- **Encryption at rest** — secrets are Fernet-encrypted with a key derived from
  `CHRONOKEEP_ENCRYPTION_KEY` (falls back to `CHRONOKEEP_SECRET_KEY`). Set a
  stable value and keep it safe — changing it makes stored secrets unrecoverable.
- **HashiCorp Vault** — the LDAP bind password may be a `vault://…` reference;
  broader Vault-backed source secrets are planned.

See `.env.example` for every setting.

---

## Security notes

- Host keys are pinned to `data/ssh/known_hosts` on first connect and verified
  thereafter.
- Sessions are signed cookies — set a strong `CHRONOKEEP_SECRET_KEY` and
  `CHRONOKEEP_COOKIE_SECURE=true` behind HTTPS.
- Run Chronokeep behind a TLS-terminating reverse proxy.
- For least privilege, use a dedicated backup user with the hardened
  `authorized_keys` line; for strict read-only pull, pair the key with
  `rrsync -ro /` via a forced `command=`.
- Password auth (`sshpass`) is supported for legacy hosts but discouraged —
  prefer keys or agent forwarding.
- **Pre/post hooks and some advanced options execute on the Chronokeep host.**
  A source's pre/post shell hooks run on the backup server, and `extra SSH
  options` / `extra rsync args` can carry command-executing flags (e.g.
  `ProxyCommand`, `--rsh`). Treat the ability to edit a source as equivalent to
  shell access on the server, and restrict who can.

Full deployment guidance and the vulnerability-reporting process are in
[SECURITY.md](SECURITY.md).

---

## Architecture

```
FastAPI (web admin, auth)  ─┐
APScheduler (cron per src) ─┼─> engine/  rotation + rsync runner + restore + ssh
SQLAlchemy / SQLite        ─┘            (subprocess rsync over ssh)
htmx + hand-written CSS ("Night Watch" console), self-hosted fonts — offline, single container
```

- **`engine/rotation.py`** — pure, unit-tested rotation planner + filesystem ops.
- **`engine/runner.py`** — builds & runs rsync, streams live progress, parses
  `--stats`, records runs.
- **`engine/restore.py`** — sandboxed snapshot browsing + restore.
- **`engine/ssh.py`** — ed25519 keygen, known_hosts pinning, transport command.
- **`scheduler.py`** — one cron job per enabled source.
- **`auth/`, `secrets/`** — local/LDAP auth and Vault-backed secret resolution.

SQLite is the default; the data layer is plain SQLAlchemy 2.0, so swapping in
Postgres is a URL change. A deeper tour for contributors is in
[CONTRIBUTING.md](CONTRIBUTING.md).

---

## Development

```bash
make install     # uv venv + dev deps
make test        # pytest (incl. real-rsync hard-link tests)
make run         # local web admin on :8080
make preview     # render the UI with fixture data, no DB/auth needed
```

See **[CONTRIBUTING.md](CONTRIBUTING.md)** for the architecture tour, the test
layout, and how to make common changes.

---

## Roadmap

**Organizations, nested groups and scoped roles** are live — manage them from
**Organizations** and **Users** in the top bar (see the Features list above).
Still on the list: broader Vault-backed source secrets, and a per-field
inherit/override toggle for the two settings the host form can't yet express as
a clean tri-state (`include_paths` and the privileged `extra_*` keys).

---

## License

[MIT](LICENSE) © Dennis Ullrich
