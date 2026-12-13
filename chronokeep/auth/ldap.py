"""LDAP bind authentication (optional)."""
from __future__ import annotations

import logging
from dataclasses import dataclass

from ..config import get_settings
from ..secrets import resolve_secret

log = logging.getLogger("chronokeep.auth.ldap")


@dataclass
class LdapResult:
    username: str
    display_name: str
    is_admin: bool


def authenticate(username: str, password: str) -> LdapResult | None:
    """Bind as a service account, find the user, then bind as them to verify."""
    s = get_settings()
    if not (s.ldap_uri and s.ldap_user_base):
        return None
    if not password:
        return None

    import ldap3

    server = ldap3.Server(s.ldap_uri, get_info=ldap3.NONE)
    bind_pw = resolve_secret(s.ldap_bind_password)
    try:
        svc = ldap3.Connection(
            server, user=s.ldap_bind_dn, password=bind_pw, auto_bind=True
        )
    except Exception as exc:  # noqa: BLE001
        log.error("LDAP service bind failed: %s", exc)
        return None

    user_filter = s.ldap_user_filter.format(username=ldap3.utils.conv.escape_filter_chars(username))
    svc.search(
        s.ldap_user_base, user_filter,
        attributes=["cn", "displayName", "memberOf"],
    )
    if not svc.entries:
        return None
    entry = svc.entries[0]
    user_dn = entry.entry_dn

    try:
        user_conn = ldap3.Connection(server, user=user_dn, password=password, auto_bind=True)
        user_conn.unbind()
    except Exception:  # noqa: BLE001
        return None  # wrong password

    is_admin = False
    if s.ldap_admin_group:
        member_of = [str(v) for v in (entry.memberOf.values if "memberOf" in entry else [])]
        is_admin = s.ldap_admin_group in member_of

    display = str(entry.displayName) if "displayName" in entry else username
    return LdapResult(username=username, display_name=display, is_admin=is_admin)
