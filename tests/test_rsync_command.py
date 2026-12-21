"""The rsync argv builder — the contract the whole engine depends on."""

from __future__ import annotations

from pathlib import Path

import pytest

from chronokeep.engine.runner import build_rsync_command
from chronokeep.models import AuthMethod, Source

TRANSPORT = "ssh -p 22 -o BatchMode=yes"


def _source(**over) -> Source:
    s = Source(
        name="acme",
        slug="acme",
        dest_subdir="acme",
        ssh_host="host.example.com",
        ssh_port=22,
        ssh_user="backup",
        auth_method=AuthMethod.key,
        include_paths=["/etc", "/var/www"],
        exclude_patterns=[],
        one_file_system=False,
        retention=7,
        schedule_cron="0 2 * * *",
        bandwidth_limit_kbps=None,
        timeout_seconds=3600,
        extra_rsync_args=[],
    )
    for k, v in over.items():
        setattr(s, k, v)
    return s


def test_core_flags_and_paths(tmp_path):
    argv = build_rsync_command(_source(), tmp_path / "snap", None, TRANSPORT)
    assert argv[0] == "rsync"
    for flag in ("-a", "-R", "--delete", "--numeric-ids", "--stats"):
        assert flag in argv
    # the transport string is handed straight to -e
    assert argv[argv.index("-e") + 1] == TRANSPORT
    # include paths become remote args, in order, before the local target
    assert "backup@host.example.com:/etc" in argv
    assert "backup@host.example.com:/var/www" in argv
    assert argv[-1] == str(tmp_path / "snap") + "/"
    # no link-dest on a full run
    assert "--link-dest" not in argv


def test_link_dest_and_tuning_flags(tmp_path):
    link = tmp_path / "latest"
    link.mkdir()
    src = _source(
        one_file_system=True,
        bandwidth_limit_kbps=2048,
        exclude_patterns=["*.tmp", "cache/**"],
        extra_rsync_args=["--acls", "--xattrs"],
    )
    argv = build_rsync_command(src, tmp_path / "snap", link, TRANSPORT)
    i = argv.index("--link-dest")
    assert Path(argv[i + 1]) == link.resolve()
    assert "--one-file-system" in argv
    assert argv[argv.index("--bwlimit") + 1] == "2048"
    assert argv.count("--exclude") == 2
    assert "--acls" in argv and "--xattrs" in argv


def test_transport_is_passed_through_verbatim(tmp_path):
    argv = build_rsync_command(_source(), tmp_path / "snap", None, "ssh -p 2200 -i /tmp/k")
    assert argv[argv.index("-e") + 1] == "ssh -p 2200 -i /tmp/k"


def test_end_of_options_marker_precedes_operands(tmp_path):
    """A '--' sits after every option (including the extra_rsync_args escape
    hatch) and before the remote source specs + local target, so a host or path
    beginning with '-' can't be read as an rsync option."""
    argv = build_rsync_command(
        _source(extra_rsync_args=["--acls"]), tmp_path / "snap", None, TRANSPORT
    )
    assert "--" in argv
    i = argv.index("--")
    assert argv.index("--acls") < i  # options stay before the marker
    assert i < argv.index("backup@host.example.com:/etc")  # remote specs after
    assert argv[-1] == str(tmp_path / "snap") + "/"  # local target still last


@pytest.mark.parametrize(
    "bad", [{"ssh_user": "-oProxyCommand=touch /tmp/x"}, {"ssh_host": "-x"}, {"ssh_user": "ro ot"}]
)
def test_build_rsync_command_rejects_option_injection(tmp_path, bad):
    """The backup sink validates the *effective* identity, so an inherited or
    legacy ssh_user/ssh_host that could be read as an option fails the run
    instead of reaching the argv."""
    with pytest.raises(ValueError):
        build_rsync_command(_source(**bad), tmp_path / "snap", None, TRANSPORT)


def test_ipv6_host_is_bracketed_in_remote_spec(tmp_path):
    # Stored bracketed (legacy) or bare, the spec rsync sees is user@[addr]:path.
    for host in ("2001:db8::1", "[2001:db8::1]"):
        argv = build_rsync_command(_source(ssh_host=host), tmp_path / "snap", None, TRANSPORT)
        assert "backup@[2001:db8::1]:/etc" in argv


def test_directory_login_reaches_remote_spec(tmp_path):
    argv = build_rsync_command(
        _source(ssh_user="alice@corp.local"), tmp_path / "snap", None, TRANSPORT
    )
    assert "alice@corp.local@host.example.com:/etc" in argv
