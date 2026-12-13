"""Restore browsing + path-traversal sandboxing."""

from __future__ import annotations

import pytest

from chronokeep.config import get_settings
from chronokeep.engine import restore
from chronokeep.engine.rotation import COMPLETE_MARKER
from chronokeep.models import AuthMethod, Source


def _source() -> Source:
    s = Source(
        name="acme",
        slug="acme",
        dest_subdir="acme",
        ssh_host="h",
        ssh_port=22,
        ssh_user="backup",
        auth_method=AuthMethod.key,
        secret_ref=None,
        include_paths=["/etc"],
        exclude_patterns=[],
        one_file_system=False,
        retention=7,
        schedule_cron="0 2 * * *",
        timeout_seconds=3600,
        extra_rsync_args=[],
    )
    return s


@pytest.fixture
def populated(clean_db):
    storage = get_settings().storage_dir
    snap = storage / "acme" / "2026-01-01T000000"
    (snap / "etc").mkdir(parents=True)
    (snap / "etc" / "hosts").write_text("127.0.0.1 localhost\n")
    (snap / "etc" / "ssh").mkdir()
    (snap / COMPLETE_MARKER).write_text("done\n")
    return _source(), "2026-01-01T000000"


def test_browse_lists_dirs_first_and_hides_marker(populated):
    source, snap = populated
    entries = restore.browse(source, snap, "")
    names = [e.name for e in entries]
    assert COMPLETE_MARKER not in names
    assert "etc" in names
    assert entries[0].is_dir  # directories sorted first


def test_browse_descends_into_subpath(populated):
    source, snap = populated
    entries = restore.browse(source, snap, "etc")
    names = {e.name for e in entries}
    assert {"hosts", "ssh"} <= names
    hosts = next(e for e in entries if e.name == "hosts")
    assert not hosts.is_dir
    assert hosts.size > 0


def test_browse_rejects_path_traversal(populated):
    source, snap = populated
    with pytest.raises(ValueError):
        restore.browse(source, snap, "../../../../etc/passwd")


def test_snapshot_root_rejects_escape(populated):
    source, _ = populated
    with pytest.raises(ValueError):
        restore.snapshot_root(source, "../../etc")
