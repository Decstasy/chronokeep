"""User & role management: creation, grants, LDAP guard, last-admin guard."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select

from chronokeep import db as dbmod
from chronokeep.models import AuthMethod, AuthSource, Membership, Organization, Source, User
from chronokeep.web.app import app


def _bootstrap_admin(client):
    client.post(
        "/setup",
        data={"username": "admin", "password": "sup3rsecret!", "password2": "sup3rsecret!"},
    )


def _get_user(db, username):
    return db.scalar(select(User).where(User.username == username))


def test_create_user_and_scoped_grant(client):
    _bootstrap_admin(client)
    db = dbmod.SessionLocal()
    try:
        org_a = db.scalar(select(Organization))
        org_b = Organization(name="Beta", slug="beta", settings_json={})
        db.add(org_b)
        db.flush()
        db.add(Source(
            name="ha", slug="ha", dest_subdir="ha", ssh_host="a", organization_id=org_a.id,
            auth_method=AuthMethod.agent,
        ))
        db.add(Source(
            name="hb", slug="hb", dest_subdir="hb", ssh_host="b", organization_id=org_b.id,
            auth_method=AuthMethod.agent,
        ))
        db.commit()
        a_id = org_a.id
    finally:
        db.close()

    # create a user
    r = client.post("/users", data={"username": "bob", "password": "bobbob12"}, follow_redirects=False)
    assert r.status_code == 302
    db = dbmod.SessionLocal()
    try:
        bob = _get_user(db, "bob")
        assert bob is not None and not bob.is_admin
        bob_id = bob.id
    finally:
        db.close()

    # grant viewer on org A
    client.post(
        f"/users/{bob_id}/memberships",
        data={"role": "viewer", "org_id": str(a_id)},
        follow_redirects=False,
    )

    # bob logs in and sees only org A's host
    bc = TestClient(app)
    assert bc.post("/login", data={"username": "bob", "password": "bobbob12"}).status_code in (200, 302)
    body = bc.get("/").text
    assert "ha" in body and "hb" not in body


def test_users_page_renders(client):
    _bootstrap_admin(client)
    client.post("/users", data={"username": "zoe", "password": "zoezoe12"}, follow_redirects=False)
    body = client.get("/users").text
    assert "Users &amp; roles" in body and "zoe" in body and "admin" in body


def test_last_admin_cannot_be_demoted_or_disabled(client):
    _bootstrap_admin(client)
    db = dbmod.SessionLocal()
    try:
        admin = _get_user(db, "admin")
        aid = admin.id
    finally:
        db.close()
    client.post(f"/users/{aid}/admin", follow_redirects=False)  # try revoke
    client.post(f"/users/{aid}/active", follow_redirects=False)  # try disable
    db = dbmod.SessionLocal()
    try:
        admin = db.get(User, aid)
        assert admin.is_admin and admin.is_active  # both refused
    finally:
        db.close()


def test_second_admin_can_be_promoted_then_demoted(client):
    _bootstrap_admin(client)
    client.post("/users", data={"username": "cara", "password": "caracara1"}, follow_redirects=False)
    db = dbmod.SessionLocal()
    try:
        cid = _get_user(db, "cara").id
    finally:
        db.close()
    client.post(f"/users/{cid}/admin", follow_redirects=False)  # promote
    db = dbmod.SessionLocal()
    try:
        assert db.get(User, cid).is_admin
    finally:
        db.close()
    client.post(f"/users/{cid}/admin", follow_redirects=False)  # demote (admin count was 2)
    db = dbmod.SessionLocal()
    try:
        assert not db.get(User, cid).is_admin
    finally:
        db.close()


def test_ldap_user_admin_flag_is_not_togglable(client):
    _bootstrap_admin(client)
    db = dbmod.SessionLocal()
    try:
        u = User(username="dir", display_name="dir", auth_source=AuthSource.ldap, is_admin=False)
        db.add(u)
        db.commit()
        uid = u.id
    finally:
        db.close()
    r = client.post(f"/users/{uid}/admin", follow_redirects=False)
    assert r.status_code == 400
    db = dbmod.SessionLocal()
    try:
        assert not db.get(User, uid).is_admin
    finally:
        db.close()


def test_membership_can_be_removed(client):
    _bootstrap_admin(client)
    client.post("/users", data={"username": "eve", "password": "eveeve12"}, follow_redirects=False)
    db = dbmod.SessionLocal()
    try:
        org = db.scalar(select(Organization))
        eid = _get_user(db, "eve").id
        oid = org.id
    finally:
        db.close()
    client.post(f"/users/{eid}/memberships", data={"role": "operator", "org_id": str(oid)})
    db = dbmod.SessionLocal()
    try:

        mid = db.scalar(select(Membership.id).where(Membership.user_id == eid))
        assert mid is not None
    finally:
        db.close()
    client.post(f"/users/{eid}/memberships/{mid}/delete", follow_redirects=False)
    db = dbmod.SessionLocal()
    try:

        assert db.scalar(select(Membership.id).where(Membership.user_id == eid)) is None
    finally:
        db.close()
