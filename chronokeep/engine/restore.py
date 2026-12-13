"""Restore: browse snapshot contents and push selections back to a host."""
from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

from ..config import get_settings
from ..models import AuthMethod, Source
from ..secrets import resolve_secret
from . import ssh


def snapshot_root(source: Source, snapshot: str) -> Path:
    root = (get_settings().storage_dir / source.dest_subdir / snapshot).resolve()
    storage = get_settings().storage_dir.resolve()
    if storage not in root.parents and root != storage:
        raise ValueError("snapshot path escapes storage root")
    return root


@dataclass
class Entry:
    name: str
    path: str  # relative to the snapshot root
    is_dir: bool
    size: int
    links: int  # inode hard-link count — handy to see the dedup at work


def browse(source: Source, snapshot: str, subpath: str = "") -> list[Entry]:
    """List one directory level inside a snapshot. ``subpath`` is sandboxed."""
    base = snapshot_root(source, snapshot)
    target = (base / subpath.lstrip("/")).resolve()
    if base not in target.parents and target != base:
        raise ValueError("path escapes snapshot root")
    if not target.exists():
        return []
    entries: list[Entry] = []
    for p in sorted(target.iterdir(), key=lambda x: (not x.is_dir(), x.name)):
        if p.name == ".chronokeep-complete":
            continue
        st = p.stat()
        rel = str(p.relative_to(base))
        entries.append(
            Entry(p.name, rel, p.is_dir(), st.st_size, st.st_nlink)
        )
    return entries


def restore_to_host(
    source: Source,
    snapshot: str,
    subpath: str,
    dest_host: str,
    dest_user: str,
    dest_path: str,
    *,
    port: int = 22,
    delete: bool = False,
    dry_run: bool = False,
) -> subprocess.CompletedProcess:
    """rsync a snapshot subtree back to a (possibly different) host."""
    base = snapshot_root(source, snapshot)
    src = (base / subpath.lstrip("/")).resolve()
    if base not in src.parents and src != base:
        raise ValueError("path escapes snapshot root")

    use_agent = source.auth_method == AuthMethod.agent
    key_name = None if use_agent else (source.secret_ref or ssh.DEFAULT_KEY_NAME)
    transport = ssh.ssh_transport_command(
        port=port, key_name=key_name, use_agent=use_agent
    )

    argv = ["rsync", "-a", "--numeric-ids", "-e", transport]
    if dry_run:
        argv += ["-n", "-v"]
    if delete:
        argv.append("--delete")
    # trailing slash: copy the *contents* of src into dest_path
    argv.append(str(src) + "/")
    argv.append(f"{dest_user}@{dest_host}:{dest_path}")

    password = None
    if source.auth_method == AuthMethod.password:
        password = resolve_secret(source.secret_ref)
        argv = ["sshpass", "-e", *argv]

    import os

    env = dict(os.environ)
    if password:
        env["SSHPASS"] = password
    return subprocess.run(
        argv, capture_output=True, text=True, timeout=source.timeout_seconds + 60,
        env=env,
    )
