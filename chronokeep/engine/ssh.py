"""SSH key management and transport command construction."""

from __future__ import annotations

import subprocess
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from ..config import get_settings

DEFAULT_KEY_NAME = "chronokeep"


def _key_paths(name: str) -> tuple[Path, Path]:
    ssh_dir = get_settings().ssh_dir
    return ssh_dir / name, ssh_dir / f"{name}.pub"


def generate_keypair(name: str = DEFAULT_KEY_NAME, comment: str = "chronokeep") -> str:
    """Generate an ed25519 keypair into the data dir. Returns the public key."""
    get_settings().ensure_dirs()
    priv_path, pub_path = _key_paths(name)

    key = Ed25519PrivateKey.generate()
    priv_bytes = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.OpenSSH,
        encryption_algorithm=serialization.NoEncryption(),
    )
    pub_bytes = key.public_key().public_bytes(
        encoding=serialization.Encoding.OpenSSH,
        format=serialization.PublicFormat.OpenSSH,
    )
    pub_text = pub_bytes.decode() + f" {comment}\n"

    priv_path.write_bytes(priv_bytes)
    priv_path.chmod(0o600)
    pub_path.write_text(pub_text)
    pub_path.chmod(0o644)
    return pub_text.strip()


def public_key(name: str = DEFAULT_KEY_NAME) -> str | None:
    _, pub_path = _key_paths(name)
    return pub_path.read_text().strip() if pub_path.exists() else None


def private_key_path(name: str = DEFAULT_KEY_NAME) -> Path:
    priv_path, _ = _key_paths(name)
    return priv_path


def key_exists(name: str = DEFAULT_KEY_NAME) -> bool:
    return _key_paths(name)[0].exists()


def authorized_keys_line(pub: str, *, restrict: bool = True) -> str:
    """A locked-down authorized_keys line to paste on each source host.

    Uses ``restrict`` (disables pty/forwarding/etc). For maximum lockdown pair
    this with ``rrsync -ro /`` via ``command=`` on the source, but that path is
    host-specific so we keep the broadly-compatible restricted form here.
    """
    opts = "restrict" if restrict else "no-pty"
    return f"{opts} {pub}"


def scan_host_key(host: str, port: int = 22) -> str:
    """ssh-keyscan a host; returns known_hosts lines (for pinning on add)."""
    out = subprocess.run(
        ["ssh-keyscan", "-p", str(port), "-T", "10", host],
        capture_output=True,
        text=True,
        timeout=30,
    )
    return out.stdout


def known_hosts_path() -> Path:
    return get_settings().ssh_dir / "known_hosts"


def pin_host_key(host: str, port: int = 22) -> bool:
    """Append host keys to our known_hosts if not already present."""
    lines = scan_host_key(host, port)
    if not lines.strip():
        return False
    kh = known_hosts_path()
    existing = kh.read_text() if kh.exists() else ""
    token = host if port == 22 else f"[{host}]:{port}"
    if token in existing:
        return True
    with kh.open("a") as fh:
        fh.write(lines)
    kh.chmod(0o600)
    return True


def ssh_transport_command(*, port: int, key_name: str | None, use_agent: bool) -> str:
    """Build the string passed to ``rsync -e``."""
    parts = [
        "ssh",
        "-p",
        str(port),
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=accept-new",
        "-o",
        f"UserKnownHostsFile={known_hosts_path()}",
        "-o",
        "ConnectTimeout=15",
    ]
    if key_name and not use_agent:
        parts += ["-i", str(private_key_path(key_name)), "-o", "IdentitiesOnly=yes"]
    return " ".join(parts)
