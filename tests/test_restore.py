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


def test_browse_tolerates_dangling_symlink(populated):
    """A snapshot can contain a symlink whose target wasn't backed up (e.g.
    /etc/mtab -> /proc/self/mounts). browse() must list it, not 500."""
    source, snap = populated
    storage = get_settings().storage_dir
    etc = storage / "acme" / snap / "etc"
    (etc / "mtab").symlink_to("/proc/self/mounts/does-not-exist")

    entries = restore.browse(source, snap, "etc")
    by_name = {e.name: e for e in entries}
    assert "mtab" in by_name  # listed, no exception
    assert not by_name["mtab"].is_dir  # a symlink is shown as a leaf, not followed


def test_browse_rejects_path_traversal(populated):
    source, snap = populated
    with pytest.raises(ValueError):
        restore.browse(source, snap, "../../../../etc/passwd")


def test_snapshot_root_rejects_escape(populated):
    source, _ = populated
    with pytest.raises(ValueError):
        restore.snapshot_root(source, "../../etc")


def test_build_restore_argv_dir_gets_trailing_slash(tmp_path):
    d = tmp_path / "etc"
    d.mkdir()
    argv = restore.build_restore_argv(d, "u@h:/dst", "ssh -p 22")
    assert argv[-2] == str(d) + "/"
    assert argv[-1] == "u@h:/dst"


def test_build_restore_argv_file_has_no_trailing_slash(tmp_path):
    f = tmp_path / "hosts"
    f.write_text("x\n")
    argv = restore.build_restore_argv(f, "u@h:/dst", "ssh -p 22")
    assert argv[-2] == str(f)  # no trailing slash → rsync won't choke on 'file/'


def test_build_restore_argv_flags():
    argv = restore.build_restore_argv(
        __import__("pathlib").Path("/x"), "u@h:/d", "ssh", delete=True, dry_run=True
    )
    assert "--delete" in argv and "-n" in argv


def test_restore_refuses_delete_to_root():
    for dest in ("", "/", "//", "  /  "):
        with pytest.raises(ValueError):
            restore._guard_destination(dest, delete=True)


def test_restore_allows_delete_to_real_dir():
    restore._guard_destination("/restore/target", delete=True)  # no raise


def test_restore_allows_nondelete_to_root():
    restore._guard_destination("/", delete=False)  # no raise — nothing is removed
