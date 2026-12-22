# Contributing to Chronokeep

Thanks for wanting to help. This document is the map a new developer needs to
get productive quickly — the big picture first, then the day-to-day workflow.

By contributing you agree your work is licensed under the project's
[MIT License](LICENSE).

---

## The big picture

Chronokeep backs up remote Linux hosts by **pulling** their files over SSH with
rsync into **hard-linked snapshot trees**, then exposes scheduling, retention
and restore through a web admin. One process does everything (web + scheduler +
engine); state lives in SQLite.

```
                        ┌──────────────────────────────────────────┐
   browser ── HTTP ───▶ │  FastAPI app  (chronokeep/web)            │
                        │   routes · Jinja templates · session auth │
                        └───────────────┬──────────────────────────┘
                                        │ calls
            ┌───────────────────────────┼───────────────────────────┐
            ▼                           ▼                           ▼
   ┌─────────────────┐        ┌──────────────────┐       ┌──────────────────┐
   │ scheduler.py    │ fires  │  engine/         │ reads │ auth/ + secrets/ │
   │ APScheduler     │───────▶│  rotation·runner │       │ local·ldap·vault │
   │ one cron / src  │        │  restore·ssh     │       └──────────────────┘
   └─────────────────┘        └────────┬─────────┘
                                       │ subprocess
                                       ▼
                         rsync -aR --delete --link-dest … over ssh
                                       │
                                       ▼
                         storage/<source>/<timestamp>/   (hard-linked tree)
            all of the above persist to  →  SQLite (SQLAlchemy models.py)
```

### How one backup run flows (the heart of the system)

`engine/runner.py :: run_backup(source_id)` is the spine:

1. Create a `BackupRun` row (`status=running`).
2. Ask `engine/rotation.py :: plan_rotation(...)` — a **pure, side-effect-free
   function** — what to do: which old snapshot dir to **recycle** (rename, O(1),
   instead of deleting), which snapshot to hard-link from (`--link-dest`), and
   what to prune afterwards.
3. `prepare_target()` performs the cheap rename.
4. `build_rsync_command()` assembles the `rsync -aR --delete --link-dest …`
   argv (the one function the whole engine's correctness rides on — it has its
   own tests).
5. Run rsync as a subprocess, parse `--stats`, classify the exit code
   (`0`→success, `23/24`→partial, else failed).
6. On success, `finalize()` writes the `.chronokeep-complete` marker, repoints
   the `latest` symlink atomically, and prunes surplus snapshots.
7. Update the `BackupRun` row with status, sizes, duration and the full log.

**Why the recycle + `--link-dest` combination is correct** (and why we didn't
use `cp -al`) is documented at the top of `engine/rotation.py`. Read that
module docstring before touching rotation — and keep `plan_rotation` pure so it
stays unit-testable without a filesystem.

### Request lifecycle (web)

- `web/app.py` builds the app, installs the signed-cookie session middleware,
  and a **setup guard** middleware that redirects to `/setup` until an admin
  exists.
- Routes live in `web/routes/` and depend on helpers in `web/deps.py`
  (`current_user`, `require_user`, `require_admin`, the Jinja `templates`).
- Auth goes through `auth/service.py :: authenticate()`, which tries local
  (Argon2) then LDAP, provisioning LDAP users on first login.
- Secrets (`vault://…` refs) are resolved lazily by `secrets/resolver.py`.

> **Status — LDAP & Vault are experimental.** Both backends exist in the tree
> (`auth/ldap`, `secrets/`) but are **untested**, which is why they're kept out
> of the user-facing README. If you rely on either, help is very welcome: tests,
> fixes, and real-world validation are exactly what they need before they can be
> documented as supported.

---

## Repository layout

```
chronokeep/
├── config.py            # env-driven settings (CHRONOKEEP_* via pydantic)
├── db.py                # SQLAlchemy engine/session; applies Alembic at startup
├── models.py            # Source, BackupRun, User, Setting, Organization/Group/Membership
├── migrations/          # Alembic env + versioned schema migrations
├── crypto.py            # Fernet encrypt/decrypt for secrets at rest
├── settings_keys.py     # typed registry of inheritable host settings (+ privileged flags)
├── settings_resolve.py  # resolve effective host settings: global→org→group→host
├── appsettings.py       # runtime-editable global settings (key/value table)
├── scheduler.py         # APScheduler: one cron job per enabled source
├── cli.py               # `chronokeep` CLI (serve, backup, genkey, …)
├── engine/
│   ├── rotation.py      # ★ pure rotation planner + filesystem ops
│   ├── runner.py        # builds/runs rsync, records the run
│   ├── restore.py       # sandboxed snapshot browsing + push-back
│   └── ssh.py           # ed25519 keygen, known_hosts pinning, transport
├── auth/                # security (Argon2), ldap, service (unified login)
├── secrets/             # vault:// reference resolution
└── web/
    ├── app.py · deps.py
    ├── routes/          # setup, auth, dashboard, sources, restore
    ├── templates/       # Jinja (base + pages + macros, incl. the ribbon)
    └── static/          # app.css (Night Watch), app.js, self-hosted fonts + htmx
tests/                   # pytest suite (see Testing)
scripts/preview.py       # render templates with fixtures for UI work
```

---

## Development setup

Everything goes through [`uv`](https://docs.astral.sh/uv/). You also need
`rsync` and `openssh-client` on your machine (the engine shells out to them).

```bash
make install        # uv venv + uv pip install -e '.[dev]'
make test           # run the suite
make run            # web admin on http://localhost:8080 (reload mode)
```

`make help` lists all targets. If you prefer raw commands:

```bash
uv venv && uv pip install -e '.[dev]'
uv run pytest
CHRONOKEEP_DATA_DIR=./data CHRONOKEEP_STORAGE_DIR=./backups uv run chronokeep serve --reload
```

On first run the app sends you to `/setup` to create an admin and generate the
SSH key. Configuration is entirely via `CHRONOKEEP_*` environment variables —
see `.env.example` and `config.py`.

> ⚠️ **Never point `--reload` at a production data directory.** `make run` uses
> uvicorn reload; every save re-runs `alembic upgrade head` against that DB and
> can restart the process mid-run. Develop against a scratch `CHRONOKEEP_DATA_DIR`,
> not your real `./data`.

---

## Testing

```bash
make test                  # everything
uv run pytest tests/test_rotation.py -v
uv run pytest -m "not rsync"   # skip tests that shell out to a real rsync
```

What's covered and how it's wired:

- **`test_rotation.py`** — the pure planner plus an **end-to-end test that runs
  real local rsync and asserts inodes are shared** for unchanged files and not
  for changed ones. This is the most important test in the repo.
- **`test_web.py`** — drives the real ASGI app with `TestClient` through the
  whole setup → login → CRUD → logout flow.
- `conftest.py` points `CHRONOKEEP_*` at a throwaway temp dir **before** any
  `chronokeep` import, stubs out APScheduler (we test scheduling logic
  directly), and resets the DB + storage between tests.

When adding a feature, add a test. Keep engine logic testable without a running
server — prefer pure functions (like `plan_rotation`) that you can assert on
directly.

---

## Working on the UI

The frontend is server-rendered Jinja + a hand-written stylesheet
(`web/static/app.css`, the "Night Watch" console theme) and [htmx] for the few
dynamic bits — **no build step, no framework, and no CDN** (fonts and htmx are
vendored under `web/static/` so the container runs offline).

To iterate without auth or a database, render every template with fixture data:

```bash
make preview                               # → ./_preview/*.html
(cd _preview && python -m http.server 8099)
# open http://localhost:8099/dashboard.html
```

Screenshots (used in the README) are produced by serving `_preview/` and
pointing a headless browser at it, e.g.:

```bash
chromium --headless --screenshot=shot.png --window-size=1220,900 \
         http://localhost:8099/dashboard.html
```

Design conventions: all colors/spacing are CSS custom properties at the top of
`app.css`; the state-hue palette (`--fresh/--run/--warn/--fail`) carries status
meaning; **JetBrains Mono is for real machine data only** (timestamps, paths,
sizes, snapshot ids), not for decoration. The retention **ribbon** macro lives
in `templates/macros.html`.

[htmx]: https://htmx.org

---

## Code style

- Lint and format with [ruff]: `make lint` and `make fmt`. CI runs
  `ruff check .` — keep it green.
- Python ≥ 3.11. Start modules with `from __future__ import annotations`; use
  type hints throughout.
- Prefer small, pure functions for logic; keep I/O (subprocess, filesystem,
  DB) at the edges.
- Match the surrounding style — comment the *why*, not the *what*.

[ruff]: https://docs.astral.sh/ruff/

### Common changes, and where they land

| You want to… | Touch |
|---|---|
| Add an inheritable host setting | add a `SettingKey` to `settings_keys.py` (name, type, default, and `privileged=True` if it can run commands) → read it off `source.<name>` in `engine/runner.py` (the model resolves it) → surface it in `routes/sources.py::_apply_form` + `templates/source_form.html`. **Don't** add a column: inheritable settings live in each level's `settings_json` and resolve global→org→group→host. |
| Add an auth backend | `auth/` (new module) → wire into `auth/service.py::authenticate` → config in `config.py` |
| Add a secret backend | `secrets/resolver.py` |
| Add a global setting | `appsettings.py` (key + accessor) → `routes/settings.py` + `templates/settings.html` |
| Change rotation behaviour | `engine/rotation.py` (keep `plan_rotation` pure) + extend `test_rotation.py` |
| Add a CLI command | `cli.py` |
| Change the DB schema | edit `models.py`, then generate a migration (below) |

### Database migrations

Schema is owned by **Alembic** (`chronokeep/migrations/`). The app applies
migrations at startup (`init_db` → `alembic upgrade head`), and a database that
predates Alembic is bridged and stamped automatically — nobody has to wipe a DB.

To change the schema: edit the models, then autogenerate and review a migration:

```bash
make migrate                       # apply what's pending
make revision m="add source tags"  # generate from model changes, THEN read it
```

Always open the generated file and check it before committing — autogenerate is
a good first draft, not gospel (it can miss renames, data moves, server
defaults). Anything that **moves data** (backfilling a new column, lifting old
columns into `settings_json`, etc.) must be **hand-written** and verified to
preserve meaning — ideally against a copy of a real database. Migrations ship
inside the package, so they're available in the container too. Use a stable
`NNNN_description.py` filename.

CI runs **`uv run alembic check`**: the models and the migration head must
agree, so a model change without a matching migration (or vice versa) fails the
build. Run it locally before pushing.

---

## Commits & pull requests

- Branch off `main`; keep PRs focused.
- We use **[Conventional Commits]** (`feat:`, `fix:`, `docs:`, `refactor:`,
  `test:`, `chore:` …). This keeps history readable and lets release tooling
  derive version bumps and the changelog automatically.
- Make sure `make lint` and `make test` pass before opening the PR; CI runs
  both on every push and pull request.
- Describe *what* and *why*. Link any related issue.

[Conventional Commits]: https://www.conventionalcommits.org/

### Releases

Releases are automated with [release-please]. As `feat:` / `fix:` commits land
on `main`, a bot keeps an open **release PR** that bumps the version (in
`pyproject.toml` and `chronokeep/__init__.py`) and updates `CHANGELOG.md`.
Merging that PR tags `vX.Y.Z` and publishes a GitHub Release — so the version
number is a *consequence* of your commit messages, not something you edit by
hand. Dependency and Action updates arrive as [Dependabot] PRs.

[release-please]: https://github.com/googleapis/release-please
[Dependabot]: https://docs.github.com/code-security/dependabot

## Security

Found a vulnerability? Please follow [SECURITY.md](SECURITY.md) — don't open a
public issue.

Happy hacking. If anything here is unclear or out of date, a PR fixing it is a
great first contribution.
