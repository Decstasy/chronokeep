"""Unified authentication across enabled backends + LDAP user provisioning."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import AuthSource, User, utcnow
from . import ldap as ldap_backend
from . import security


def authenticate(db: Session, username: str, password: str) -> User | None:
    s = get_settings()
    backends = s.enabled_backends

    # 1) Local users (also covers the bootstrap admin regardless of config).
    user = db.execute(select(User).where(User.username == username)).scalar_one_or_none()
    if user and user.auth_source == AuthSource.local and user.is_active:
        if security.verify_password(user.password_hash, password):
            if security.needs_rehash(user.password_hash or ""):
                user.password_hash = security.hash_password(password)
            user.last_login = utcnow()
            return user
        # fall through — a local record with this name shouldn't let LDAP shadow it

    # 2) LDAP.
    if "ldap" in backends:
        result = ldap_backend.authenticate(username, password)
        if result:
            return _provision_ldap_user(db, result)

    return None


def _provision_ldap_user(db: Session, result) -> User:
    user = db.execute(
        select(User).where(User.username == result.username)
    ).scalar_one_or_none()
    if user is None:
        user = User(
            username=result.username,
            display_name=result.display_name,
            auth_source=AuthSource.ldap,
            password_hash=None,
        )
        db.add(user)
    user.display_name = result.display_name
    user.is_admin = result.is_admin
    user.is_active = True
    user.last_login = utcnow()
    db.flush()
    return user


def create_local_user(
    db: Session, username: str, password: str, *, is_admin: bool = False,
    display_name: str = "",
) -> User:
    user = User(
        username=username,
        display_name=display_name or username,
        password_hash=security.hash_password(password),
        auth_source=AuthSource.local,
        is_admin=is_admin,
    )
    db.add(user)
    db.flush()
    return user


def any_admin_exists(db: Session) -> bool:
    return db.execute(
        select(User).where(User.is_admin.is_(True))
    ).first() is not None
