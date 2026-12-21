"""Restore: browse snapshot contents and push selections back to a host."""

from __future__ import annotations

import stat as statmod
import subprocess
from dataclasses import dataclass
from pathlib import Path

from ..config import get_settings
from ..models import Source
from . import ssh


def snapshot_root(source: Source, snapshot: str) -> Path:
    # A snapshot is a single directory name directly under the source's *own*
    # storage dir. Checking only against the storage root would let
    # ``snapshot="../<other-source>/<snap>"`` resolve into another tenant's tree,
    # so anchor on the source's own directory and forbid path separators.
    storage = get_settings().storage_dir.resolve()
    source_root = (storage / source.dest_subdir).resolve()
    # dest_subdir is admin-set and could itself be '..', absolute or empty, so
    # the source's own dir must sit strictly *inside* the storage root, too.
    if storage not in source_root.parents:
        raise ValueError("source directory escapes storage root")
    name = (snapshot or "").strip()
    if not name or name in (".", "..") or "/" in name or "\\" in name:
        raise ValueError("invalid snapshot name")
    root = (source_root / name).resolve()
    if source_root not in root.parents and root != source_root:
        raise ValueError("snapshot path escapes snapshot root")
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
    for p in target.iterdir():
        if p.name == ".chronokeep-complete":
            continue
        try:
            # lstat, not stat: a snapshot faithfully contains symlinks, and a
            # backed-up dangling link (e.g. /etc/mtab -> a /proc path) would make
            # a following stat() raise FileNotFoundError and 500 the whole listing.
            st = p.lstat()
        except OSError:
            # Entry vanished between iterdir() and lstat() — just skip it.
            continue
        rel = str(p.relative_to(base))
        entries.append(Entry(p.name, rel, statmod.S_ISDIR(st.st_mode), st.st_size, st.st_nlink))
    entries.sort(key=lambda e: (not e.is_dir, e.name))
    return entries


def _guard_destination(dest_path: str, *, delete: bool) -> None:
    """Refuse a mirror-delete onto an empty or root destination.

    A direct POST can bypass the form, so this must live on the server: with
    ``--delete`` and dest ``/`` (or empty), rsync would wipe everything on the
    target that isn't in the restored set.
    """
    norm = (dest_path or "").strip()
    if delete and norm.rstrip("/") == "":  # '' or '/' (and '//' etc.)
        raise ValueError(
            "Refusing --delete restore to the filesystem root. "
            "Choose a specific destination directory."
        )


def build_restore_argv(
    src: Path,
    dest: str,
    transport_command: str,
    *,
    delete: bool = False,
    dry_run: bool = False,
) -> list[str]:
    """Assemble the restore rsync argv.

    The trailing slash (copy *contents* of src) is added only for a directory;
    a single file must be sent as-is or rsync errors on ``file/``.
    """
    argv = ["rsync", "-a", "--numeric-ids", "-e", transport_command]
    if dry_run:
        argv += ["-n", "-v"]
    if delete:
        argv.append("--delete")
    # End option parsing so a dest like ``-oProxyCommand=…`` can't be read as an
    # rsync option. dest_user/host/path are also validated in restore_to_host.
    argv.append("--")
    src_arg = str(src) + "/" if src.is_dir() else str(src)
    argv.append(src_arg)
    argv.append(dest)
    return argv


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
    # Validate the operator-supplied destination before it reaches the argv: a
    # value beginning with '-' would otherwise be read as an rsync/ssh option.
    dest_host = ssh.validate_ssh_host(dest_host)
    dest_user = ssh.validate_ssh_user(dest_user)
    dest_path = ssh.validate_remote_path(dest_path)

    base = snapshot_root(source, snapshot)
    src = (base / subpath.lstrip("/")).resolve()
    if base not in src.parents and src != base:
        raise ValueError("path escapes snapshot root")

    _guard_destination(dest_path, delete=delete)

    from .. import appsettings

    transport = ssh.build_transport(
        source.auth_method, source.secret_enc, port, appsettings.effective_ssh_options(source)
    )

    argv = build_restore_argv(
        src, f"{ssh.rsync_remote(dest_user, dest_host)}:{dest_path}", transport.command, delete=delete, dry_run=dry_run
    )
    if transport.password:
        argv = ["sshpass", "-e", *argv]

    import os

    env = dict(os.environ)
    if transport.password:
        env["SSHPASS"] = transport.password
    try:
        return subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=source.timeout_seconds + 60,
            env=env,
        )
    finally:
        transport.cleanup()
