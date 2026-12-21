"""SSH key generation and transport command construction.

Keys are per-source: each source gets its own ed25519 keypair. The private key
is stored **encrypted** in the database (never on disk persistently); it is
materialised to a ``0600`` temp file only for the duration of a run and removed
afterwards. The public key is kept in the clear — it's what the operator
installs on the remote host.
"""
from __future__ import annotations

import ipaddress
import os
import re
import shlex
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .. import crypto
from ..config import get_settings
from ..models import AuthMethod

# --- Remote-identity validation --------------------------------------------
#
# ssh_user/ssh_host (and a restore's destination) are interpolated into an rsync
# spec like ``user@host:/path`` and, through ``-e ssh``, handed to the ssh child
# as arguments. A value that begins with ``-`` (e.g. ``-oProxyCommand=…``) would
# be parsed as an option and run an arbitrary command on the Chronokeep host.
# Validate at every entry point — source save and restore — so such a value
# never reaches the argv. The rsync builders additionally insert a ``--``
# end-of-options marker as a structural second layer.
_HOST_RE = re.compile(r"\A(?!-)[A-Za-z0-9._-]+\Z")


def validate_ssh_user(user: str) -> str:
    """Return a stripped, safe SSH login name, or raise ``ValueError``.

    Only what enables option injection or breaks the ``user@host:path`` spec is
    rejected: a leading ``-``, whitespace/control characters, ``:`` and ``/``.
    Directory logins such as ``alice@corp.local``, ``DOMAIN\\alice`` and machine
    accounts ending in ``$`` stay valid — rsync splits the login at the *last*
    ``@`` and the values only ever travel as argv, never through a shell.
    """
    u = (user or "").strip()
    if (
        not u
        or u.startswith("-")
        or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in u)
        or ":" in u
        or "/" in u
    ):
        raise ValueError(
            f"Invalid SSH user {user!r}: must not be empty, start with '-', or "
            "contain whitespace, control characters, ':' or '/'."
        )
    return u


def validate_ssh_host(host: str) -> str:
    """Return a stripped, safe hostname/IP, or raise ``ValueError``.

    IP addresses are returned **bare** — ``[2001:db8::1]`` becomes
    ``2001:db8::1`` — because ssh and ssh-keyscan take the address unbracketed.
    Use :func:`rsync_remote` to build the bracketed form rsync needs.
    """
    h = (host or "").strip()
    candidate = h[1:-1] if h.startswith("[") and h.endswith("]") else h
    try:
        ipaddress.ip_address(candidate)
    except ValueError:
        if candidate == h and _HOST_RE.match(h):
            return h
        raise ValueError(
            f"Invalid SSH host {host!r}: use a hostname or IP address (letters, "
            "digits, dot, dash; IPv6 with or without brackets) that doesn't "
            "start with '-'."
        ) from None
    return candidate


def rsync_remote(user: str, host: str) -> str:
    """The ``user@host`` prefix of an rsync remote spec.

    An IPv6 host is bracketed (``user@[2001:db8::1]``) so rsync doesn't mistake
    its colons for the host/path separator; rsync strips the brackets again
    before handing the host to ssh.
    """
    return f"{user}@[{host}]" if ":" in host else f"{user}@{host}"


def validate_remote_path(path: str) -> str:
    """Return a stripped destination path, or raise ``ValueError``.

    Rejects the empty string, a leading ``-`` (rsync would read it as an option)
    and control characters.
    """
    p = (path or "").strip()
    if not p or p.startswith("-") or any(c in p for c in "\n\r\0"):
        raise ValueError(
            f"Invalid destination path {path!r}: must not be empty, begin with "
            "'-', or contain control characters."
        )
    return p


def generate_keypair(comment: str = "chronokeep") -> tuple[str, str]:
    """Generate an ed25519 keypair. Returns ``(private_openssh_pem, public_line)``."""
    key = Ed25519PrivateKey.generate()
    private_pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.OpenSSH,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()
    public_line = (
        key.public_key()
        .public_bytes(
            encoding=serialization.Encoding.OpenSSH,
            format=serialization.PublicFormat.OpenSSH,
        )
        .decode()
        + f" {comment}"
    )
    return private_pem, public_line


def authorized_keys_line(pub: str, *, restrict: bool = True) -> str:
    """A locked-down ``authorized_keys`` line to paste on a source host.

    Uses ``restrict`` (disables pty/forwarding/etc). For maximum lockdown pair
    this with ``rrsync -ro /`` via a forced ``command=`` on the source, but that
    path is host-specific so we keep the broadly-compatible restricted form here.
    """
    opts = "restrict" if restrict else "no-pty"
    return f"{opts} {pub}"


# --------------------------------------------------------------------------- #
# known_hosts pinning
# --------------------------------------------------------------------------- #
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
    kh.parent.mkdir(parents=True, exist_ok=True)
    existing = kh.read_text() if kh.exists() else ""
    token = host if port == 22 else f"[{host}]:{port}"
    if token in existing:
        return True
    with kh.open("a") as fh:
        fh.write(lines)
    kh.chmod(0o600)
    return True


# --------------------------------------------------------------------------- #
# transport
# --------------------------------------------------------------------------- #
@dataclass
class Transport:
    """The ``ssh …`` string for ``rsync -e``, plus any decrypted password.

    If a temp private-key file was written, :meth:`cleanup` removes it — always
    call it in a ``finally``.
    """

    command: str
    password: str | None = None
    _keyfile: str | None = None

    def cleanup(self) -> None:
        if self._keyfile and os.path.exists(self._keyfile):
            try:
                os.unlink(self._keyfile)
            except OSError:
                pass

    def argv(self) -> list[str]:
        """The transport split back into a command list (respecting quoting)."""
        return shlex.split(self.command)


def build_transport(
    auth_method: AuthMethod,
    secret_enc: str | None,
    port: int,
    extra_options: str = "",
) -> Transport:
    """Construct the SSH transport for a source's auth method.

    - **key**: decrypt the private key, write it to a ``0600`` temp file, use
      ``-i``. Batch mode on (never prompts).
    - **agent**: rely on a forwarded ssh-agent. Batch mode on.
    - **password**: decrypt the password for ``sshpass``. Batch mode is **off**
      and pubkey auth disabled, otherwise ssh would never accept a password.

    ``extra_options`` is an admin-provided string of additional ssh args
    (e.g. ``-o ServerAliveInterval=30``). It is placed **before** the built-in
    options so that a duplicated ``-o`` wins — ssh honours the first value seen.
    """
    opts = ["ssh", "-p", str(port)]
    if extra_options.strip():
        opts += shlex.split(extra_options)  # admin options first → override defaults
    opts += [
        "-o",
        "StrictHostKeyChecking=accept-new",
        "-o",
        f"UserKnownHostsFile={known_hosts_path()}",
        "-o",
        "ConnectTimeout=15",
    ]

    if auth_method == AuthMethod.password:
        password = crypto.decrypt(secret_enc) if secret_enc else None
        opts += [
            "-o",
            "PreferredAuthentications=password",
            "-o",
            "PubkeyAuthentication=no",
            "-o",
            "NumberOfPasswordPrompts=1",
        ]
        return Transport(shlex.join(opts), password=password)

    if auth_method == AuthMethod.agent:
        opts += ["-o", "BatchMode=yes"]
        return Transport(shlex.join(opts))

    # key auth
    opts += ["-o", "BatchMode=yes"]
    keyfile: str | None = None
    if secret_enc:
        private_pem = crypto.decrypt(secret_enc)
        if not private_pem.endswith("\n"):
            private_pem += "\n"
        ssh_dir = get_settings().ssh_dir
        ssh_dir.mkdir(parents=True, exist_ok=True)
        fd, keyfile = tempfile.mkstemp(prefix="key-", dir=str(ssh_dir))
        os.write(fd, private_pem.encode())
        os.close(fd)
        os.chmod(keyfile, 0o600)
        opts += ["-i", keyfile, "-o", "IdentitiesOnly=yes"]
    return Transport(shlex.join(opts), _keyfile=keyfile)
