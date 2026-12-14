"""Per-host key generation and transport construction."""

from __future__ import annotations

import os

from chronokeep import crypto
from chronokeep.engine import ssh
from chronokeep.models import AuthMethod


def test_generate_keypair_returns_valid_material():
    private_pem, public_line = ssh.generate_keypair("myhost")
    assert public_line.startswith("ssh-ed25519 ")
    assert public_line.endswith(" myhost")
    assert private_pem.startswith("-----BEGIN OPENSSH PRIVATE KEY-----")
    # each call is a fresh key
    assert ssh.generate_keypair()[0] != private_pem


def test_authorized_keys_line_is_restricted():
    _, pub = ssh.generate_keypair()
    line = ssh.authorized_keys_line(pub)
    assert line.startswith("restrict ")
    assert pub in line


def test_key_transport_materializes_tempfile_then_cleans_up(clean_db):
    private_pem, _ = ssh.generate_keypair()
    enc = crypto.encrypt(private_pem)
    t = ssh.build_transport(AuthMethod.key, enc, 2222)
    try:
        assert "-p 2222" in t.command
        assert "BatchMode=yes" in t.command
        assert "IdentitiesOnly=yes" in t.command
        assert str(ssh.known_hosts_path()) in t.command
        assert t.password is None
        # the private key was written to a 0600 temp file and referenced via -i
        assert t._keyfile and os.path.exists(t._keyfile)
        assert ("-i " + t._keyfile) in t.command
        assert (os.stat(t._keyfile).st_mode & 0o777) == 0o600
    finally:
        t.cleanup()
    assert not os.path.exists(t._keyfile)  # removed on cleanup


def test_agent_transport_has_no_key():
    t = ssh.build_transport(AuthMethod.agent, None, 22)
    assert "-i " not in t.command
    assert "IdentitiesOnly" not in t.command
    assert "BatchMode=yes" in t.command
    assert t.password is None
    t.cleanup()


def test_password_transport_enables_password_auth():
    enc = crypto.encrypt("hunter2")
    t = ssh.build_transport(AuthMethod.password, enc, 22)
    try:
        assert t.password == "hunter2"
        assert "PreferredAuthentications=password" in t.command
        assert "PubkeyAuthentication=no" in t.command
        # the original bug: BatchMode=yes disables password auth entirely
        assert "BatchMode=yes" not in t.command
    finally:
        t.cleanup()


def test_extra_options_precede_defaults_so_a_duplicate_wins():
    # ssh honours the first value seen for a repeated -o, so the user's option
    # must come before the built-in default.
    t = ssh.build_transport(AuthMethod.agent, None, 22, "-o ConnectTimeout=60")
    argv = t.argv()
    user_idx = argv.index("ConnectTimeout=60")
    default_idx = argv.index("ConnectTimeout=15")
    assert user_idx < default_idx
    t.cleanup()


def test_extra_options_with_quoted_value_round_trip():
    t = ssh.build_transport(AuthMethod.agent, None, 22, '-o ProxyCommand="ssh -W %h:%p jump"')
    # shlex.join/split keeps the space-bearing value as a single token
    assert "ProxyCommand=ssh -W %h:%p jump" in t.argv()
    t.cleanup()
