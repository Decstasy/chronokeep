"""Restore browsing + path-traversal sandboxing."""

from __future__ import annotations

import pytest

from chronokeep.config import get_settings
from chronokeep.engine import restore, ssh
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


# --- Argument-injection hardening (CodeQL py/command-line-injection #15) ----


def test_snapshot_root_blocks_cross_tenant_traversal(populated):
    """A source must not be able to reach another source's snapshots by naming a
    snapshot like '../<other-subdir>/<snap>'."""
    source, _ = populated  # source.dest_subdir == "acme"
    storage = get_settings().storage_dir
    (storage / "beta" / "2026-02-02T000000" / "etc").mkdir(parents=True)
    with pytest.raises(ValueError):
        restore.snapshot_root(source, "../beta/2026-02-02T000000")


def test_snapshot_root_rejects_separators_and_dotdot(populated):
    source, _ = populated
    for bad in ("", ".", "..", "a/b", "a\\b", "../x"):
        with pytest.raises(ValueError):
            restore.snapshot_root(source, bad)


@pytest.mark.parametrize("bad", ["-oProxyCommand=sh", "-e", "a host", "ho;st", "", "-", "a/b", "u@h"])
def test_validate_ssh_host_rejects_unsafe(bad):
    with pytest.raises(ValueError):
        ssh.validate_ssh_host(bad)


def test_validate_ssh_host_accepts_normal():
    assert ssh.validate_ssh_host("  web01.acme.internal ") == "web01.acme.internal"
    assert ssh.validate_ssh_host("10.0.0.5") == "10.0.0.5"


@pytest.mark.parametrize(
    "given,bare",
    [
        ("[2001:db8::1]", "2001:db8::1"),
        ("2001:db8::1", "2001:db8::1"),
        (" [::1] ", "::1"),
        ("fe80::1%eth0", "fe80::1%eth0"),
        ("[10.0.0.5]", "10.0.0.5"),
    ],
)
def test_validate_ssh_host_returns_ip_unbracketed(given, bare):
    # ssh and ssh-keyscan take the bare address; brackets are only for rsync.
    assert ssh.validate_ssh_host(given) == bare


@pytest.mark.parametrize("bad", ["[web01]", "[-oProxyCommand=x]", "[2001:db8::1", "2001:db8::zz"])
def test_validate_ssh_host_rejects_bad_brackets_and_ipv6(bad):
    with pytest.raises(ValueError):
        ssh.validate_ssh_host(bad)


def test_rsync_remote_brackets_only_ipv6():
    assert ssh.rsync_remote("root", "web01") == "root@web01"
    assert ssh.rsync_remote("root", "10.0.0.5") == "root@10.0.0.5"
    assert ssh.rsync_remote("root", "2001:db8::1") == "root@[2001:db8::1]"


@pytest.mark.parametrize(
    "bad", ["-oProxyCommand=x", "ro ot", "", "-x", "a:b", "a/b", "a\tb", "a\nb", "a\x00b"]
)
def test_validate_ssh_user_rejects_unsafe(bad):
    with pytest.raises(ValueError):
        ssh.validate_ssh_user(bad)


def test_validate_ssh_user_accepts_normal():
    assert ssh.validate_ssh_user(" backup ") == "backup"


@pytest.mark.parametrize("login", ["alice@corp.local", "CORP\\alice", "WS01$", "first.last-2"])
def test_validate_ssh_user_accepts_directory_logins(login):
    # AD/SSSD logins: rsync splits user@host at the last '@', and the value only
    # ever travels as argv, so '@', '\\' and '$' are safe.
    assert ssh.validate_ssh_user(login) == login


@pytest.mark.parametrize("subdir", ["../../..", "..", ".", "", "/etc"])
def test_snapshot_root_rejects_dest_subdir_outside_storage(populated, subdir):
    """dest_subdir is admin-set; it must not move the source root to (or above)
    the storage root, or browse/restore could read arbitrary host directories."""
    source, snap = populated
    source.dest_subdir = subdir
    with pytest.raises(ValueError):
        restore.snapshot_root(source, snap)


@pytest.mark.parametrize("bad", ["", "   ", "-rsh", "/etc\npwn", "/a\rb"])
def test_validate_remote_path_rejects_unsafe(bad):
    with pytest.raises(ValueError):
        ssh.validate_remote_path(bad)


def test_validate_remote_path_accepts_normal():
    assert ssh.validate_remote_path(" /restore/target ") == "/restore/target"


def test_restore_to_host_rejects_option_injection(populated):
    """The operator-controlled destination (dest_user/dest_path are free even for
    non-admin operators) must never reach the rsync argv as an option."""
    source, snap = populated
    for host, user, path in (
        ("-oProxyCommand=touch /tmp/pwn", "backup", "/restore"),  # admin cross-host
        ("h", "-oProxyCommand=x", "/restore"),  # operator: free user field
        ("h", "backup", "-x"),  # operator: free path field
    ):
        with pytest.raises(ValueError):
            restore.restore_to_host(source, snap, "", host, user, path)


def test_build_restore_argv_ends_options_before_operands(tmp_path):
    d = tmp_path / "etc"
    d.mkdir()
    argv = restore.build_restore_argv(d, "u@h:/dst", "ssh", delete=True, dry_run=True)
    assert "--" in argv
    i = argv.index("--")
    assert i == len(argv) - 3  # only src + dest follow the marker
    assert argv[i + 1] == str(d) + "/"
    assert argv[i + 2] == "u@h:/dst"


def test_restore_to_host_brackets_ipv6_and_keeps_directory_login(populated, monkeypatch):
    source, snap = populated
    seen = {}

    def fake_run(argv, **kw):
        seen["argv"] = argv
        return __import__("subprocess").CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(restore.subprocess, "run", fake_run)
    restore.restore_to_host(source, snap, "etc", "[2001:db8::1]", "CORP\\alice", "/restore")
    assert seen["argv"][-1] == "CORP\\alice@[2001:db8::1]:/restore"


def test_pin_host_key_uses_bare_ipv6_for_scan_and_token(tmp_path, monkeypatch):
    calls = []
    kh = tmp_path / "known_hosts"
    kh.write_text("[2001:db8::1]:2222 ssh-ed25519 AAAA\n")
    monkeypatch.setattr(ssh, "known_hosts_path", lambda: kh)
    monkeypatch.setattr(
        ssh, "scan_host_key", lambda h, p: calls.append((h, p)) or f"[{h}]:{p} ssh-ed25519 AAAA\n"
    )
    assert ssh.pin_host_key(ssh.validate_ssh_host("[2001:db8::1]"), 2222)
    assert calls == [("2001:db8::1", 2222)]
    assert kh.read_text().count("ssh-ed25519") == 1  # recognised as already pinned
