"""Symmetric encryption for secrets at rest (SSH private keys, passwords).

Uses Fernet (AES-128-CBC + HMAC) with a key derived from
``CHRONOKEEP_ENCRYPTION_KEY`` (or ``CHRONOKEEP_SECRET_KEY`` as a fallback).
Stored secrets are therefore unreadable without that env value — losing or
changing it makes existing ciphertext unrecoverable.
"""
from __future__ import annotations

import base64
import hashlib
from functools import lru_cache

from cryptography.fernet import Fernet

from .config import get_settings


@lru_cache
def _fernet() -> Fernet:
    s = get_settings()
    secret = (s.encryption_key or s.secret_key).encode()
    # Derive a valid 32-byte urlsafe-base64 Fernet key from any passphrase.
    key = base64.urlsafe_b64encode(hashlib.sha256(secret).digest())
    return Fernet(key)


def encrypt(plaintext: str) -> str:
    """Encrypt a string; returns an opaque token safe to store in the DB."""
    return _fernet().encrypt(plaintext.encode()).decode()


def decrypt(token: str) -> str:
    """Decrypt a token produced by :func:`encrypt`."""
    return _fernet().decrypt(token.encode()).decode()
