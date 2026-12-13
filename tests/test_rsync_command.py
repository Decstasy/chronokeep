"""The rsync argv builder — the contract the whole engine depends on."""

from __future__ import annotations

from pathlib import Path

from chronokeep.engine.runner import build_rsync_command
from chronokeep.models import AuthMethod, Source


def _source(**over) -> Source:
    s = Source(
        name="acme",
        slug="acme",
        dest_subdir="acme",
        ssh_host="host.example.com",
        ssh_port=22,
        ssh_user="backup",
        auth_method=AuthMethod.key,
        secret_ref=None,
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


def test_key_mode_core_flags_and_paths(tmp_path):
    argv, password = build_rsync_command(_source(), tmp_path / "snap", None)
    assert password is None
    assert argv[0] == "rsync"
    for flag in ("-a", "-R", "--delete", "--numeric-ids", "--stats"):
        assert flag in argv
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
    argv, _ = build_rsync_command(src, tmp_path / "snap", link)
    i = argv.index("--link-dest")
    assert Path(argv[i + 1]) == link.resolve()
    assert "--one-file-system" in argv
    assert argv[argv.index("--bwlimit") + 1] == "2048"
    assert argv.count("--exclude") == 2
    assert "--acls" in argv and "--xattrs" in argv


def test_password_mode_wraps_with_sshpass(tmp_path):
    src = _source(auth_method=AuthMethod.password, secret_ref="hunter2")
    argv, password = build_rsync_command(src, tmp_path / "snap", None)
    assert argv[0] == "sshpass"
    assert argv[1] == "-e"
    assert "rsync" in argv
    assert password == "hunter2"


def test_custom_port_in_transport(tmp_path):
    src = _source(ssh_port=2200)
    argv, _ = build_rsync_command(src, tmp_path / "snap", None)
    transport = argv[argv.index("-e") + 1]
    assert "-p 2200" in transport
