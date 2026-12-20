# Security Policy

Chronokeep holds SSH credentials and reaches into other machines, so security
reports are taken seriously.

## Reporting a vulnerability

**Please do not open a public issue for security problems.**

Instead, either:

- open a [GitHub private security advisory](https://github.com/decstasy/chronokeep/security/advisories/new), or
- email **git@decstasy.de** with details and, if possible, a proof of concept.

You'll get an acknowledgement within a few days. Once a fix is available we'll
coordinate a disclosure date with you and credit you (unless you'd rather stay
anonymous).

## Supported versions

Chronokeep is pre-1.0; only the latest released version receives security
fixes until the project stabilises.

## Security model — what to keep in mind when deploying

- **The admin UI is the keys to the kingdom.** Anyone who can authenticate can
  trigger backups and restores against your hosts. Put Chronokeep behind a
  TLS-terminating reverse proxy, set a strong `CHRONOKEEP_SECRET_KEY`, and set
  `CHRONOKEEP_COOKIE_SECURE=true`. A ready-made internet-facing stack (Traefik +
  Let's Encrypt, rate-limited login, host firewall) is in
  [`deploy/public/`](deploy/public/) — and **create the admin before the domain
  is reachable**, since an un-bootstrapped instance lets the first visitor claim
  the admin account.
- **Secrets at rest.** Per-host SSH private keys and passwords are stored
  **Fernet-encrypted** in the database, keyed by `CHRONOKEEP_ENCRYPTION_KEY`
  (falling back to `CHRONOKEEP_SECRET_KEY`). Keep that value safe and backed up —
  it is the key to every stored secret, and losing it loses them. Private keys
  are only materialised to a `0600` temp file for the duration of a run.
- **Host keys** are pinned to `data/ssh/known_hosts` on first connect and
  verified thereafter — don't disable host-key checking.
- **Least privilege on sources:** use a dedicated backup user with the hardened
  `authorized_keys` line Chronokeep generates. For strict read-only pull,
  pair the key with `rrsync -ro /` via a forced `command=`.
- **Pre/post hooks and `extra_rsync_args`** run shell commands on the
  Chronokeep host. Only grant admin to people you'd trust with a shell there.

See the "Security notes" section of the [README](README.md) for deployment
specifics.
