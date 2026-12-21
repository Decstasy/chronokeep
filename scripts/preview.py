"""Render every template with seeded fixture data to standalone HTML.

Lets you iterate on the UI (and screenshot it) without a running server,
auth, or a database. Usage:

    uv run python scripts/preview.py ./_preview
    (cd ./_preview && python -m http.server 8099)
    # then open http://localhost:8099/dashboard.html

Serving over HTTP (rather than file://) matters so the absolute /static/*
asset paths resolve; this script symlinks the real static tree into the
output directory for you.
"""

from __future__ import annotations

import os
import shutil
import sys
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

os.environ.setdefault("CHRONOKEEP_DATA_DIR", "/tmp/chronokeep-preview/data")
os.environ.setdefault("CHRONOKEEP_STORAGE_DIR", "/tmp/chronokeep-preview/backups")
os.environ.setdefault("CHRONOKEEP_SECRET_KEY", "preview-only")

import chronokeep  # noqa: E402
from chronokeep.models import AuthMethod, RunStatus  # noqa: E402
from chronokeep.web.deps import templates  # noqa: E402

OUT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "_preview")
os.makedirs(OUT, exist_ok=True)

static_src = os.path.join(os.path.dirname(chronokeep.__file__), "web", "static")
link = os.path.join(OUT, "static")
if os.path.islink(link) or os.path.exists(link):
    (os.unlink if os.path.islink(link) else shutil.rmtree)(link)
os.symlink(static_src, link)

env = templates.env
now = datetime(2026, 12, 13, 2, 14)


def run(sid, rid, status, mins_ago, dur, xfer, snap, name, link_dest=None, log=""):
    total = xfer * 40
    reg = int(xfer / 900)
    sent = max(xfer // 2000, 1)
    recv = xfer + xfer // 400
    net = sent + recv
    stats = {
        "total_files": reg + 440,
        "created_files": reg,
        "deleted_files": 0,
        "literal_bytes": xfer,
        "matched_bytes": 0,
        "bytes_sent": sent,
        "bytes_received": recv,
        "breakdown": {"reg": reg, "dir": 380, "link": 60},
    }
    return NS(
        id=rid,
        source_id=sid,
        source=NS(name=name),
        trigger=NS(value="manual"),
        status=status,
        started_at=now - timedelta(minutes=mins_ago),
        finished_at=now - timedelta(minutes=mins_ago) + timedelta(seconds=dur),
        duration_seconds=float(dur),
        bytes_transferred=xfer,
        total_bytes=total,
        num_files=reg,
        stats=stats,
        network_bytes=net,
        throughput_bps=(net / dur if dur else None),
        unchanged_bytes=max(total - xfer, 0),
        snapshot_name=snap,
        link_dest_name=link_dest,
        recycled_from=("2026-12-06T020000" if link_dest else None),
        rsync_exit_code=0 if status != RunStatus.failed else 23,
        log=log,
    )


def source(i, name, user, host, port, enabled, retention, cron):
    return NS(
        id=i,
        name=name,
        slug=name,
        ssh_user=user,
        ssh_host=host,
        ssh_port=port,
        enabled=enabled,
        retention=retention,
        schedule_cron=cron,
        include_paths=["/etc", "/var/www"],
        exclude_patterns=[],
        one_file_system=False,
        dest_subdir=name,
        secret_ref=None,
        secret_enc="gAAAAABencrypted",
        ssh_public_key="ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIK9chronokeepExamplePublicKeyValue " + name,
        prev_ssh_public_key=None,
        prev_secret_enc=None,
        auth_method=AuthMethod.key,
        bandwidth_limit_kbps=None,
        timeout_seconds=21600,
        extra_rsync_args=[],
        extra_ssh_options=None,
        pre_hook=None,
        post_hook=None,
    )


user = NS(
    username="dj", display_name="DJ", is_admin=True,
    role_label="administrator", can_create_sources=True,
)

# Org/group picker + inheritance fixtures for the source form.
from chronokeep.settings_keys import DEFAULTS as _DEFAULTS  # noqa: E402


def _grp(gid, name, org_id, parent=None):
    g = NS(id=gid, name=name, org_id=org_id, parent_id=(parent.id if parent else None))
    chain = ([parent] if parent else []) + [g]
    g.ancestor_chain = lambda chain=chain: chain
    return g


_orgs_fx = [NS(id=1, name="Acme")]
_g_infra = _grp(1, "Infra", 1)
_groups_fx = [_g_infra, _grp(2, "Databases", 1, _g_infra)]
_form_ctx = dict(orgs=_orgs_fx, groups=_groups_fx, raw={}, inherited=dict(_DEFAULTS))
srcs = [
    source(1, "acme-web-01", "backup", "web01.acme.internal", 22, True, 7, "0 2 * * *"),
    source(2, "postgres-primary", "root", "db.acme.internal", 22, True, 14, "0 */6 * * *"),
    source(3, "mail-store", "backup", "mail.acme.internal", 2222, False, 30, "30 1 * * *"),
]
last = {
    1: run(
        1,
        11,
        RunStatus.success,
        720,
        487,
        1_240_000_000,
        "2026-12-13T020000",
        "acme-web-01",
        "2026-12-12T020000",
    ),
    2: run(
        2,
        12,
        RunStatus.running,
        3,
        180,
        92_000_000,
        "2026-12-13T020000",
        "postgres-primary",
        "2026-12-12T200000",
    ),
    3: run(3, 13, RunStatus.failed, 1560, 44, 0, None, "mail-store"),
}


def row(s, lr, nxt, snaps, state, label, running, org_id=1, group_ids=""):
    return {
        "source": s,
        "last": lr,
        "next": nxt,
        "snapshots": snaps,
        "state": state,
        "label": label,
        "running": running,
        "filled": min(snaps, s.retention),
        "total": s.retention,
        "used": (lr.total_bytes if lr else None),
        "ok_ts": now,
        "ok_epoch": int(now.timestamp()),
        "org_id": org_id,
        "group_ids": group_ids,
    }


rows = [
    row(srcs[0], last[1], now + timedelta(hours=14), 7, "healthy", "healthy", False),
    row(srcs[1], last[2], now + timedelta(hours=4), 11, "running", "running", True, group_ids="5"),
    row(srcs[2], last[3], None, 30, "failed", "failed", False, org_id=2),
]
recent = [
    last[2],
    last[1],
    run(
        1,
        10,
        RunStatus.success,
        2160,
        501,
        980_000_000,
        "2026-12-12T020000",
        "acme-web-01",
        "2026-12-11T020000",
    ),
    last[3],
    run(
        2,
        9,
        RunStatus.partial,
        540,
        150,
        61_000_000,
        "2026-12-12T200000",
        "postgres-primary",
        "2026-12-12T140000",
    ),
]
detail_runs = [
    last[1],
    run(
        1,
        10,
        RunStatus.success,
        2160,
        501,
        980_000_000,
        "2026-12-12T020000",
        "acme-web-01",
        "2026-12-11T020000",
    ),
    run(
        1,
        8,
        RunStatus.partial,
        3600,
        455,
        1_020_000_000,
        "2026-12-11T020000",
        "acme-web-01",
        "2026-12-10T020000",
    ),
]
snapshots = [f"2026-12-{d:02d}T020000" for d in (13, 12, 11, 10, 9, 8, 7)]
sample_log = (
    "[plan] new=2026-12-13T020000 recycle=2026-12-06T020000 link_dest=2026-12-12T020000 prune=[]\n"
    "[rsync] rsync -a -R --delete --numeric-ids --stats --link-dest .../2026-12-12T020000 "
    "backup@web01.acme.internal:/etc backup@web01.acme.internal:/var/www .../2026-12-13T020000/\n"
    "Number of regular files transferred: 487\n"
    "Total file size: 49,200,310,992 bytes\n"
    "Total transferred file size: 1,240,118,004 bytes\n"
    "[finalize] latest -> 2026-12-13T020000"
)
entries = [
    NS(name="etc", path="etc", is_dir=True, size=0, links=1),
    NS(name="var", path="var", is_dir=True, size=0, links=1),
    NS(name="hosts", path="hosts", is_dir=False, size=312, links=7),
    NS(name="nginx.conf", path="nginx.conf", is_dir=False, size=2481, links=4),
]
pubkey = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIK9chronokeepExamplePublicKeyValue chronokeep"

pages = {
    "login.html": dict(error=None, user=None),
    "setup.html": dict(
        error=None,
        key_exists=True,
        user=None,
        public_key=pubkey,
        authorized_line="restrict " + pubkey,
    ),
    "dashboard.html": dict(
        user=user,
        rows=rows,
        recent=recent,
        active="dashboard",
        fleet_sum={"healthy": 1, "running": 1, "overdue": 0, "failed": 1,
                   "aborted": 0, "pending": 0, "disabled": 0},
        fleet_states=("failed", "overdue", "aborted", "running", "pending", "healthy", "disabled"),
        fleet_orgs=[NS(id=1, name="Acme"), NS(id=2, name="Beta")],
        fleet_groups=[(NS(id=5, name="Databases", org_id=1), 0), (NS(id=7, name="Analytics", org_id=1), 1)],
        total_used=5_800_000_000,
        disk={"free": 812_000_000_000, "total": 1_000_000_000_000},
    ),
    "source_detail.html": dict(
        user=user,
        source=srcs[0],
        runs=detail_runs,
        snapshots=snapshots,
        next=now + timedelta(hours=14),
        used=3_900_000_000,
        dedup=8.9,
        state="healthy",
        label="healthy",
        last=last[1],
        public_key=srcs[0].ssh_public_key,
        authorized_line="restrict " + srcs[0].ssh_public_key,
        filled=7,
        total=7,
        can_run=True,
        can_edit=True,
    ),
    "source_form.html": dict(user=user, source=None, AuthMethod=AuthMethod, **_form_ctx),
    "run_detail.html": dict(
        user=user,
        run=run(
            1,
            11,
            RunStatus.success,
            720,
            487,
            1_240_000_000,
            "2026-12-13T020000",
            "acme-web-01",
            "2026-12-12T020000",
            log=sample_log,
        ),
        can_run=True,
    ),
    "restore.html": dict(
        user=user,
        source=srcs[0],
        snapshots=snapshots,
        snapshot=snapshots[0],
        path="etc",
        parent="",
        entries=entries,
    ),
}
srcs[2].extra_ssh_options = "-o ProxyJump=bastion"
srcs[2].prev_ssh_public_key = "ssh-ed25519 AAAAoldkey mail-store"
extras = [
    ("settings.html", "settings.html", dict(
        user=user, active="settings",
        ssh_options="-o ServerAliveInterval=30", log_retention_runs="0",
    )),
    ("detail_running.html", "source_detail.html", dict(
        user=user, source=srcs[1], runs=detail_runs, snapshots=snapshots[:11],
        next=now + timedelta(hours=4), used=3_900_000_000, dedup=8.9,
        state="running", label="running", last=last[1],
        public_key=srcs[1].ssh_public_key, authorized_line="restrict " + srcs[1].ssh_public_key,
        filled=11, total=14, can_run=True, can_edit=True,
    )),
    ("form_edit.html", "source_form.html", dict(user=user, source=srcs[2], AuthMethod=AuthMethod, **_form_ctx)),
]

for name, ctx in pages.items():
    (open(os.path.join(OUT, name), "w")).write(env.get_template(name).render(**ctx))
    print("rendered", name)
for outfile, template, ctx in extras:
    open(os.path.join(OUT, outfile), "w").write(env.get_template(template).render(**ctx))
    print("rendered", outfile)
print(f"\nServe it:  (cd {OUT} && python -m http.server 8099)")
