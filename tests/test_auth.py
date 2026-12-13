"""Password hashing + the unified authenticate() service."""

from __future__ import annotations

from chronokeep.auth import security
from chronokeep.auth.service import (
    any_admin_exists,
    authenticate,
    create_local_user,
)


def test_argon2_hash_roundtrip():
    h = security.hash_password("correct horse battery staple")
    assert h != "correct horse battery staple"
    assert security.verify_password(h, "correct horse battery staple")
    assert not security.verify_password(h, "wrong")
    assert not security.verify_password(None, "anything")


def test_create_and_authenticate_local_user(db_session):
    assert not any_admin_exists(db_session)
    create_local_user(db_session, "alice", "s3cretpass!!", is_admin=True)
    db_session.commit()
    assert any_admin_exists(db_session)

    user = authenticate(db_session, "alice", "s3cretpass!!")
    assert user is not None and user.is_admin
    assert user.last_login is not None

    assert authenticate(db_session, "alice", "nope") is None
    assert authenticate(db_session, "ghost", "whatever") is None


def test_ldap_disabled_by_default(db_session):
    # No LDAP env configured and backend not enabled -> no shadow auth.
    assert authenticate(db_session, "ldapuser", "pw") is None
