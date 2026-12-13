"""SSH key generation and transport command construction."""

from __future__ import annotations

from chronokeep.engine import ssh


def test_generate_keypair_creates_valid_ed25519(clean_db):
    pub = ssh.generate_keypair("testkey")
    assert pub.startswith("ssh-ed25519 ")
    assert ssh.key_exists("testkey")
    # private key is OpenSSH format and locked down
    priv = ssh.private_key_path("testkey")
    assert priv.read_text().startswith("-----BEGIN OPENSSH PRIVATE KEY-----")
    assert (priv.stat().st_mode & 0o777) == 0o600
    assert ssh.public_key("testkey") == pub


def test_authorized_keys_line_is_restricted(clean_db):
    pub = ssh.generate_keypair("ak")
    line = ssh.authorized_keys_line(pub)
    assert line.startswith("restrict ")
    assert pub in line


def test_transport_command_uses_key_and_known_hosts(clean_db):
    ssh.generate_keypair("tk")
    cmd = ssh.ssh_transport_command(port=2222, key_name="tk", use_agent=False)
    assert "-p 2222" in cmd
    assert "BatchMode=yes" in cmd
    assert "IdentitiesOnly=yes" in cmd
    assert str(ssh.known_hosts_path()) in cmd
    assert str(ssh.private_key_path("tk")) in cmd


def test_transport_command_agent_mode_omits_key(clean_db):
    cmd = ssh.ssh_transport_command(port=22, key_name=None, use_agent=True)
    assert "-i " not in cmd
    assert "IdentitiesOnly" not in cmd
