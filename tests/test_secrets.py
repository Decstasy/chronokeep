"""Secret resolution: inline passthrough and vault:// reference parsing."""

from __future__ import annotations

import pytest

from chronokeep.secrets import resolve_secret
from chronokeep.secrets.resolver import SecretError


def test_none_passthrough():
    assert resolve_secret(None) is None


def test_inline_plaintext_passthrough():
    assert resolve_secret("hunter2") == "hunter2"


def test_vault_ref_without_vault_configured_raises():
    with pytest.raises(SecretError):
        resolve_secret("vault://secret/chronokeep/acme#password")


def test_vault_ref_missing_field_raises():
    with pytest.raises(SecretError, match="missing '#field'"):
        resolve_secret("vault://secret/chronokeep/acme")


def test_vault_ref_resolves_with_mocked_client(monkeypatch):
    class FakeKV:
        def read_secret_version(self, path, mount_point):  # noqa: ANN001
            assert mount_point == "secret"
            assert path == "chronokeep/acme"
            return {"data": {"data": {"password": "s3kr3t"}}}

    class FakeClient:
        secrets = type("S", (), {"kv": type("KV", (), {"v2": FakeKV()})()})()

    monkeypatch.setattr("chronokeep.secrets.resolver._client", lambda: FakeClient())
    assert resolve_secret("vault://secret/chronokeep/acme#password") == "s3kr3t"
