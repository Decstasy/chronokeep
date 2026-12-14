"""The hard-link snapshot rotation algorithm (rsnapshot-style, modernized).

Per source, snapshots live under ``<storage>/<dest_subdir>/`` as timestamped
directories plus a ``latest`` symlink to the newest *successful* one::

    acme-web/
        2026-12-11T020000/
        2026-12-12T020000/
        2026-12-13T020000/
        latest -> 2026-12-13T020000

Each run, honouring the user's space-saving design:

1.  If we are at the retention limit, **rename** (``os.rename``, O(1)) the
    *oldest* snapshot directory to the new timestamp instead of ``rm -rf``-ing
    it. No recursive unlink, no fresh allocation.
2.  rsync into that directory with ``--link-dest=<latest>`` and ``--delete``.
    Unchanged files become hard links to the previous snapshot's inode (just a
    link-count bump, ~0 bytes); changed files are written fresh; files gone
    from the source are removed.

Why ``--link-dest`` rather than a separate ``cp -al`` pass: carrying the
recycled oldest directory forward is safe *and* optimal, because stable files
across snapshots already share one inode — so "keeping the recycled copy" means
keeping that shared inode (no duplication), while files that changed since the
oldest snapshot but match ``latest`` get re-linked to ``latest`` by rsync. One
pass, maximum dedup. See tests/test_rotation.py for the invariants.
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

SNAPSHOT_FMT = "%Y-%m-%dT%H%M%S"
SNAPSHOT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{6}$")
COMPLETE_MARKER = ".chronokeep-complete"
LATEST_LINK = "latest"


def new_snapshot_name(now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    return now.strftime(SNAPSHOT_FMT)


def list_snapshots(dest_root: Path) -> list[str]:
    """All snapshot dir names under ``dest_root``, newest first."""
    if not dest_root.exists():
        return []
    names = [p.name for p in dest_root.iterdir() if p.is_dir() and SNAPSHOT_RE.match(p.name)]
    return sorted(names, reverse=True)


def disk_usage(path: Path) -> int | None:
    """Real on-disk bytes under ``path``, counting each hard-linked inode once.

    Uses ``du -sb`` (fast, inode-aware) and parses the number even when ``du``
    exits non-zero on an unreadable entry (it still prints a running total).
    Falls back to a Python inode-dedup walk if ``du`` isn't usable. ``None`` when
    the path is absent or nothing could be measured.
    """
    if not path.exists():
        return None
    try:
        proc = subprocess.run(
            ["du", "-sb", "--", str(path)],
            capture_output=True,
            text=True,
            timeout=600,
        )
        # du prints "<bytes>\t<path>"; trust the number regardless of exit code.
        first = proc.stdout.split("\t", 1)[0].strip() if proc.stdout else ""
        if first.isdigit():
            return int(first)
    except (OSError, subprocess.SubprocessError):
        pass
    return _disk_usage_py(path)


def _disk_usage_py(path: Path) -> int | None:
    total = 0
    seen: set[int] = set()
    found = False
    for p in path.rglob("*"):
        try:
            st = p.lstat()
        except OSError:
            continue
        found = True
        if st.st_ino in seen:  # count each inode once — reflects real hardlink usage
            continue
        seen.add(st.st_ino)
        total += st.st_size
    return total if found else 0


def is_complete(path: Path) -> bool:
    return (path / COMPLETE_MARKER).exists()


def mark_complete(path: Path) -> None:
    (path / COMPLETE_MARKER).write_text(datetime.now(UTC).isoformat() + "\n")


def latest_complete(dest_root: Path) -> str | None:
    """Newest snapshot that finished successfully — the hard-link basis."""
    for name in list_snapshots(dest_root):
        if is_complete(dest_root / name):
            return name
    return None


@dataclass(frozen=True)
class RotationPlan:
    new_name: str
    #: Existing snapshot to rename into ``new_name`` (the recycle trick), or None.
    recycle_from: str | None
    #: Snapshot to pass as ``--link-dest`` for hard-linking, or None (first run).
    link_dest: str | None
    #: Snapshots to delete after a successful run (over-retention leftovers).
    prune: tuple[str, ...]


def plan_rotation(
    snapshots_newest_first: list[str],
    complete_newest_first: list[str],
    retention: int,
    new_name: str,
) -> RotationPlan:
    """Pure, deterministic planner — no filesystem access. Easy to unit-test.

    ``snapshots_newest_first``   all existing snapshot names (newest first)
    ``complete_newest_first``    subset that carry the completion marker
    ``retention``                how many snapshots to keep (>=1)
    ``new_name``                 timestamp for the snapshot we're about to make
    """
    retention = max(1, retention)
    existing = list(snapshots_newest_first)
    complete = set(complete_newest_first)
    link_dest = complete_newest_first[0] if complete_newest_first else None
    # Incomplete dirs are the debris of failed/aborted runs — not real snapshots.
    incomplete = [s for s in existing if s not in complete]  # newest-first

    recycle_from: str | None = None
    if incomplete:
        # Reuse a dead directory first (even under retention): this reclaims the
        # slot a failed/aborted run left behind instead of eating a good snapshot.
        recycle_from = incomplete[-1]  # the oldest dead dir
    elif len(existing) >= retention:
        oldest = existing[-1]
        # Don't cannibalise our own hard-link basis unless it's the only option.
        if oldest != link_dest or len(existing) == 1:
            recycle_from = oldest
        else:
            recycle_from = existing[-2] if len(existing) >= 2 else None

    survivors = [s for s in existing if s != recycle_from]
    # Prune: anything beyond the retention budget (the new snapshot takes one
    # slot) PLUS any remaining dead directory, so debris never lingers.
    over = survivors[retention - 1 :]
    dead = [s for s in survivors if s not in complete]
    prune = list(dict.fromkeys(over + dead))  # union, order-preserving

    return RotationPlan(
        new_name=new_name,
        recycle_from=recycle_from,
        link_dest=link_dest,
        prune=tuple(prune),
    )


def prepare_target(dest_root: Path, plan: RotationPlan) -> Path:
    """Apply the cheap rename step and return the dir rsync should write into."""
    dest_root.mkdir(parents=True, exist_ok=True)
    target = dest_root / plan.new_name
    if plan.recycle_from:
        src = dest_root / plan.recycle_from
        if src.exists() and not target.exists():
            os.rename(src, target)  # O(1) recycle — the whole point
    target.mkdir(parents=True, exist_ok=True)
    return target


def finalize(dest_root: Path, plan: RotationPlan) -> None:
    """Mark the new snapshot complete, repoint ``latest``, prune surplus."""
    target = dest_root / plan.new_name
    mark_complete(target)
    _point_latest(dest_root, plan.new_name)
    for name in plan.prune:
        _rm_rf(dest_root / name)


def _point_latest(dest_root: Path, name: str) -> None:
    link = dest_root / LATEST_LINK
    tmp = dest_root / (LATEST_LINK + ".tmp")
    if tmp.is_symlink() or tmp.exists():
        tmp.unlink()
    tmp.symlink_to(name)
    os.replace(tmp, link)  # atomic swap


def _rm_rf(path: Path) -> None:
    import shutil

    if path.is_symlink():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path, ignore_errors=True)
