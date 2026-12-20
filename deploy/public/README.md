# Public deployment — HTTPS with Traefik + Let's Encrypt

This stack puts Chronokeep on the public internet behind **[Traefik v3]**, which
obtains and renews a **Let's Encrypt** certificate automatically. Traefik's ACME
client *is* [lego], so this is the "acme/lego" setup — you don't run or configure
lego yourself.

```
            :80  ─ redirect ─▶  :443 (TLS)
internet ─▶ Traefik ───────────────────────▶ chronokeep:8080   (no host port)
            │  Let's Encrypt (lego) ACME
            └─ security headers · /login rate-limit
```

Only Traefik is exposed (80/443). **Chronokeep publishes no host port** — it's
reachable solely through Traefik on the shared Docker network. Traefik uses the
**file provider**, not the Docker socket, so the internet-facing proxy has no
root-equivalent access to your host.

## Prerequisites

- A DNS name with an **A** (and optionally **AAAA**) record pointing at this host.
- Inbound **80 and 443** reachable from the internet (80 is required for the
  HTTP-01 ACME challenge).
- Docker + the Compose plugin, and a backups path on a **hard-link-capable**
  filesystem (ext4/xfs/btrfs/zfs).

## Setup

1. **Configure.**

   ```bash
   cd deploy/public
   cp .env.example .env
   # edit .env: CHRONOKEEP_DOMAIN, ACME_EMAIL, CHRONOKEEP_BACKUPS_DIR,
   #            CHRONOKEEP_SECRET_KEY + CHRONOKEEP_ENCRYPTION_KEY (openssl rand -hex 32)
   ```

2. **Create the admin BEFORE the site is public.** Until an admin exists,
   `/setup` is open — whoever reaches the domain first becomes admin. Bootstrap
   it directly against the data volume first:

   ```bash
   docker compose run --rm chronokeep chronokeep create-admin admin 'your-strong-password'
   ```

   > The password is a CLI argument, so it lands in your shell history. Clear it
   > afterwards (`history -d $((HISTCMD-1))`) or set a throwaway password here and
   > change it in the UI after first login.

3. **(Recommended) Issue a staging cert first.** Let's Encrypt has strict rate
   limits; a misconfigured first run can get you blocked for hours. Uncomment
   `ACME_CASERVER` (staging) in `.env`, bring the stack up, confirm it works
   (you'll get an untrusted cert — that's expected), then re-comment it, remove
   the staging cert, and restart for a real certificate:

   ```bash
   docker compose up -d --build
   # ... verify, then switch to production:
   docker volume rm public_traefik-acme     # drop the staging cert (project = this dir's name)
   docker compose up -d
   ```

4. **Go live.**

   ```bash
   docker compose up -d --build
   ```

   Visit `https://<your-domain>` and log in. Watch issuance with
   `docker compose logs -f traefik`.

## Host firewall (nftables)

`nftables.conf` is an **optional** host firewall for the box. Read it before
applying — it carries the important caveat and a lockout-safe apply recipe.

The key thing to understand: **Docker publishes container ports through the
FORWARD/NAT path, not INPUT.** So 80/443 reach Traefik regardless of host INPUT
rules, and this ruleset deliberately does not touch FORWARD (doing so would break
Docker's NAT and Chronokeep's own outbound SSH/rsync and ACME). It only tightens
what can reach **host** services (e.g. sshd). It never runs `flush ruleset`, so
Docker's own tables are left intact.

```bash
sudo nft -c -f nftables.conf        # syntax-check only
# apply with a 60s auto-rollback so a mistake can't lock you out — see the file header
```

## Security checklist

- [ ] `CHRONOKEEP_SECRET_KEY` and `CHRONOKEEP_ENCRYPTION_KEY` are unique, random,
      and **backed up** (losing the encryption key makes stored SSH secrets
      unrecoverable).
- [ ] Admin created before the domain was reachable (no setup takeover).
- [ ] Cookies are `Secure` (this stack forces `CHRONOKEEP_COOKIE_SECURE=true`).
- [ ] `/login` rate-limit suits you (tune `login-ratelimit` in
      `traefik/dynamic/chronokeep.yml`; raise `sourceCriterion.ipStrategy.depth`
      if you add a CDN in front).
- [ ] Back up the `chronokeep-data` volume (the SQLite DB + per-host SSH keys).
- [ ] Remember: a source's pre/post hooks and `extra SSH/rsync` options run
      **on this host** — only trusted admins should edit sources.

## Updating

Migrations apply automatically on start and only move forward, so **back up the
DB first**:

```bash
docker run --rm -v public_chronokeep-data:/d -v "$PWD":/out alpine \
  cp /d/chronokeep.db /out/chronokeep.db.bak
docker compose pull 2>/dev/null; docker compose up -d --build
```

## Troubleshooting certificates

- **Challenge fails:** confirm port 80 is reachable from the internet and DNS
  resolves to this host. If you have an AAAA record, make sure IPv6 actually
  works end to end (broken IPv6 is a common HTTP-01 failure; the nftables file
  keeps ICMPv6 open for that reason).
- **Rate-limited:** you hit production too many times — use `ACME_CASERVER`
  staging until it's green, then switch.
- **Traefik won't start / cert file errors:** the cert lives in the
  `traefik-acme` named volume (Traefik requires it be private); don't bind-mount
  a world-readable file for it.

[Traefik v3]: https://doc.traefik.io/traefik/
[lego]: https://go-acme.github.io/lego/
