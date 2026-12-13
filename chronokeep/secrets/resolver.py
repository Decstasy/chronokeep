"""Resolve secret references.

A ``secret_ref`` is either a plaintext value (discouraged) or a reference:

    vault://<mount>/<path>#<field>      e.g. vault://secret/chronokeep/acme#ssh_key
    vault://<path>#<field>              uses the default KV mount from settings

Vault is optional; if a ``vault://`` ref is used without Vault configured we
raise a clear error rather than silently falling back.
"""

from __future__ import annotations

from functools import lru_cache

from ..config import get_settings


class SecretError(RuntimeError):
    pass


@lru_cache
def _client():  # pragma: no cover - thin wrapper around hvac
    import hvac

    s = get_settings()
    if not s.vault_addr or not s.vault_token:
        raise SecretError("Vault is not configured (CHRONOKEEP_VAULT_ADDR/TOKEN).")
    client = hvac.Client(url=s.vault_addr, token=s.vault_token)
    if not client.is_authenticated():
        raise SecretError("Vault authentication failed.")
    return client


def resolve_secret(ref: str | None) -> str | None:
    """Return the plaintext secret for a ref, or the value itself if inline."""
    if ref is None:
        return None
    if not ref.startswith("vault://"):
        return ref  # inline plaintext

    s = get_settings()
    body = ref[len("vault://") :]
    if "#" not in body:
        raise SecretError(f"Vault ref missing '#field': {ref}")
    path_part, field = body.rsplit("#", 1)
    parts = path_part.split("/", 1)
    if len(parts) == 2 and parts[0] in ("secret", s.vault_kv_mount):
        mount, path = parts[0], parts[1]
    else:
        mount, path = s.vault_kv_mount, path_part

    client = _client()
    data = client.secrets.kv.v2.read_secret_version(path=path, mount_point=mount)
    secret = data["data"]["data"]
    if field not in secret:
        raise SecretError(f"Field '{field}' not found at {mount}/{path}")
    return secret[field]
