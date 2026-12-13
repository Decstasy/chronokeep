"""Secrets-at-rest encryption."""

from __future__ import annotations

from chronokeep import crypto


def test_roundtrip():
    assert crypto.decrypt(crypto.encrypt("s3cret-password")) == "s3cret-password"


def test_ciphertext_is_not_plaintext():
    token = crypto.encrypt("hello")
    assert token != "hello"
    assert "hello" not in token
    assert crypto.decrypt(token) == "hello"


def test_two_encryptions_differ_but_decrypt_equal():
    a = crypto.encrypt("x")
    b = crypto.encrypt("x")
    assert a != b  # Fernet embeds a random IV + timestamp
    assert crypto.decrypt(a) == crypto.decrypt(b) == "x"


def test_handles_multiline_private_key():
    pem = "-----BEGIN OPENSSH PRIVATE KEY-----\nabc\ndef\n-----END OPENSSH PRIVATE KEY-----\n"
    assert crypto.decrypt(crypto.encrypt(pem)) == pem
