"""CLI behaviour."""

from __future__ import annotations

from pathlib import Path

from chronokeep.cli import _reload_options
from chronokeep.config import get_settings


def test_reload_watches_only_source_not_storage():
    """The dev reloader must not watch the backup storage dir.

    Otherwise a running backup (which writes thousands of files) trips WatchFiles
    and restarts the app mid-run — killing its own backup.
    """
    opts = _reload_options()
    watched = opts["reload_dirs"]
    assert len(watched) == 1

    pkg = Path(watched[0])
    assert pkg.name == "chronokeep"  # the source package, not the repo root
    assert "backups" not in str(pkg)

    # the storage dir must not sit inside the watched tree
    storage = get_settings().storage_dir.resolve()
    assert pkg not in storage.parents and pkg != storage
    assert "*/backups/*" in opts["reload_excludes"]
