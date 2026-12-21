"""Organization + group management: nesting, overrides, inheritance, guards."""

from __future__ import annotations

from chronokeep import db as dbmod
from chronokeep.models import AuthMethod, Group, Organization, Source
from chronokeep.web.routes.orgs import _overrides_from_form


def _bootstrap_admin(client):
    client.post(
        "/setup",
        data={"username": "admin", "password": "sup3rsecret!", "password2": "sup3rsecret!"},
    )


def _create_org(client, name):
    r = client.post("/orgs", data={"name": name}, follow_redirects=False)
    assert r.status_code == 302
    return int(r.headers["location"].rstrip("/").split("/")[-1])


def _create_group(client, oid, name, parent_id=None):
    data = {"name": name}
    if parent_id is not None:
        data["parent_id"] = str(parent_id)
    r = client.post(f"/orgs/{oid}/groups", data=data, follow_redirects=False)
    assert r.status_code == 302
    return int(r.headers["location"].rstrip("/").split("/")[-1])


def test_create_org_and_nested_groups(client):
    _bootstrap_admin(client)
    oid = _create_org(client, "Platform")
    gid = _create_group(client, oid, "Infra")
    cid = _create_group(client, oid, "Databases", parent_id=gid)

    db = dbmod.SessionLocal()
    try:
        child = db.get(Group, cid)
        assert child.parent_id == gid
        assert [g.name for g in child.ancestor_chain()] == ["Infra", "Databases"]
    finally:
        db.close()


def test_group_override_rejects_option_injection_ssh_user(client):
    """ssh_user is inheritable, so the group override form is another way it could
    reach an rsync argv — it must be rejected with a 400, not stored."""
    _bootstrap_admin(client)
    oid = _create_org(client, "Acme")
    gid = _create_group(client, oid, "Servers")
    r = client.post(
        f"/groups/{gid}",
        data={"name": "Servers", "ssh_user": "-oProxyCommand=touch /tmp/x"},
        follow_redirects=False,
    )
    assert r.status_code == 400


def test_org_and_group_overrides_resolve_most_specific(client):
    _bootstrap_admin(client)
    oid = _create_org(client, "Acme")
    parent = _create_group(client, oid, "Servers")
    child = _create_group(client, oid, "DB", parent_id=parent)

    # org: retention 30; parent group: retention 60; child group: no override
    client.post(f"/orgs/{oid}", data={"name": "Acme", "retention": "30"}, follow_redirects=False)
    client.post(
        f"/groups/{parent}", data={"name": "Servers", "retention": "60"}, follow_redirects=False
    )

    db = dbmod.SessionLocal()
    try:
        org = db.get(Organization, oid)
        assert org.settings_json == {"retention": 30}
        in_org = Source(
            name="a", slug="a", dest_subdir="a", ssh_host="a", organization_id=oid,
            auth_method=AuthMethod.agent,
        )
        in_child = Source(
            name="b", slug="b", dest_subdir="b", ssh_host="b", organization_id=oid,
            group_id=child, auth_method=AuthMethod.agent,
        )
        db.add_all([in_org, in_child])
        db.flush()
        assert in_org.retention == 30  # org only
        assert in_child.retention == 60  # inherits parent group through the chain
    finally:
        db.close()


def test_boolean_override_is_three_state(client):
    _bootstrap_admin(client)
    oid = _create_org(client, "Bool")
    # explicit "off" stores False (not "inherit")
    client.post(
        f"/orgs/{oid}",
        data={"name": "Bool", "one_file_system": "off"},
        follow_redirects=False,
    )
    db = dbmod.SessionLocal()
    try:
        assert db.get(Organization, oid).settings_json == {"one_file_system": False}
    finally:
        db.close()
    # "inherit" removes the override
    client.post(
        f"/orgs/{oid}", data={"name": "Bool", "one_file_system": ""}, follow_redirects=False
    )
    db = dbmod.SessionLocal()
    try:
        assert "one_file_system" not in db.get(Organization, oid).settings_json
    finally:
        db.close()


def test_cycle_is_rejected_on_reparent(client):
    _bootstrap_admin(client)
    oid = _create_org(client, "Cyc")
    a = _create_group(client, oid, "A")
    b = _create_group(client, oid, "B", parent_id=a)  # B under A
    # try to put A under B -> cycle -> 400
    r = client.post(
        f"/groups/{a}", data={"name": "A", "parent_id": str(b)}, follow_redirects=False
    )
    assert r.status_code == 400


def test_group_with_children_cannot_be_deleted(client):
    _bootstrap_admin(client)
    oid = _create_org(client, "Del")
    a = _create_group(client, oid, "A")
    _create_group(client, oid, "B", parent_id=a)
    r = client.post(f"/groups/{a}/delete", follow_redirects=False)
    # refused: redirects back to the group, group still exists
    db = dbmod.SessionLocal()
    try:
        assert db.get(Group, a) is not None
    finally:
        db.close()
    assert r.headers["location"].endswith(f"/groups/{a}")


def test_host_in_group_inherits_blank_fields_not_pinned(client):
    _bootstrap_admin(client)
    oid = _create_org(client, "Acme")
    gid = _create_group(client, oid, "DBs")
    client.post(f"/groups/{gid}", data={"name": "DBs", "retention": "60"}, follow_redirects=False)
    # create a host in the group, leaving retention BLANK on the form
    r = client.post(
        "/sources",
        data={
            "name": "db1",
            "ssh_host": "db1.internal",
            "organization_id": str(oid),
            "group_id": str(gid),
            "retention": "",  # blank => inherit, must NOT pin the group's 60
        },
        follow_redirects=False,
    )
    sid = int(r.headers["location"].rstrip("/").split("/")[-1])
    db = dbmod.SessionLocal()
    try:
        src = db.get(Source, sid)
        assert "retention" not in (src.settings_json or {})  # no host override
        assert src.retention == 60  # inherits the group
    finally:
        db.close()


def test_management_pages_render(client):
    _bootstrap_admin(client)
    oid = _create_org(client, "Platform")
    gid = _create_group(client, oid, "Infra")
    cid = _create_group(client, oid, "Databases", parent_id=gid)
    assert "Platform" in client.get("/orgs").text
    assert "Infra" in client.get(f"/orgs/{oid}").text
    body = client.get(f"/groups/{cid}").text
    assert "Databases" in body and "Infra" in body  # parent selectable


def test_non_global_save_preserves_privileged_overrides():
    # a non-global admin's form omits privileged fields; a plain save must keep
    # whatever a global admin set
    existing = {"pre_hook": "echo hi", "retention": 30}
    out = _overrides_from_form({"retention": "60"}, is_global_admin=False, existing=existing)
    assert out["pre_hook"] == "echo hi"  # preserved
    assert out["retention"] == 60  # updated


def test_global_admin_can_clear_privileged_overrides():
    out = _overrides_from_form({}, is_global_admin=True, existing={"pre_hook": "echo hi"})
    assert "pre_hook" not in out  # blank field clears it


def test_cross_org_same_name_gets_a_unique_slug(client):
    _bootstrap_admin(client)
    a = _create_org(client, "A")
    b = _create_org(client, "B")
    r1 = client.post(
        "/sources", data={"name": "web", "ssh_host": "a", "organization_id": str(a)},
        follow_redirects=False,
    )
    assert r1.status_code == 302
    r2 = client.post(
        "/sources", data={"name": "web", "ssh_host": "b", "organization_id": str(b)},
        follow_redirects=False,
    )
    assert r2.status_code == 302  # no 500, no leak
    db = dbmod.SessionLocal()
    try:
        from sqlalchemy import select

        rows = db.execute(select(Source.slug, Source.dest_subdir)).all()
        slugs = [r[0] for r in rows]
        dests = [r[1] for r in rows]
        assert len(set(slugs)) == len(slugs)  # all unique
        assert len(set(dests)) == len(dests)  # distinct on-disk dirs
    finally:
        db.close()


def test_group_name_is_escaped_not_injectable(client):
    _bootstrap_admin(client)
    oid = _create_org(client, "X")
    gid = _create_group(client, oid, "a')b")  # quote would break a naive confirm()
    body = client.get(f"/groups/{gid}").text
    assert "confirm(this.dataset.confirm)" in body  # safe handler
    assert "a')b" not in body  # raw quote sequence never reaches the markup
    assert "a&#39;)b" in body  # it's attribute-escaped


def test_host_can_override_inherited_true_to_false(client):
    _bootstrap_admin(client)
    oid = _create_org(client, "O")
    gid = _create_group(client, oid, "G")
    client.post(f"/groups/{gid}", data={"name": "G", "one_file_system": "on"})
    r = client.post(
        "/sources",
        data={
            "name": "h", "ssh_host": "h", "organization_id": str(oid),
            "group_id": str(gid), "one_file_system": "off",
        },
        follow_redirects=False,
    )
    sid = int(r.headers["location"].rstrip("/").split("/")[-1])
    db = dbmod.SessionLocal()
    try:
        s = db.get(Source, sid)
        assert s.settings_json.get("one_file_system") is False  # explicit override stored
        assert s.one_file_system is False  # beats the group's True
    finally:
        db.close()


def test_changing_org_cron_reschedules_hosts(client, monkeypatch):
    _bootstrap_admin(client)
    oid = _create_org(client, "R")
    db = dbmod.SessionLocal()
    try:
        db.add(Source(
            name="h", slug="h", dest_subdir="h", ssh_host="h", organization_id=oid,
            auth_method=AuthMethod.agent,
        ))
        db.commit()
    finally:
        db.close()
    calls = []
    monkeypatch.setattr("chronokeep.scheduler.upsert_job", lambda s: calls.append(s.id))
    client.post(f"/orgs/{oid}", data={"name": "R", "schedule_cron": "0 4 * * *"}, follow_redirects=False)
    assert len(calls) >= 1  # the org's host was re-resolved + rescheduled


def test_org_with_hosts_cannot_be_deleted(client):
    _bootstrap_admin(client)
    oid = _create_org(client, "Keep")
    db = dbmod.SessionLocal()
    try:
        db.add(Source(
            name="h", slug="h", dest_subdir="h", ssh_host="h", organization_id=oid,
            auth_method=AuthMethod.agent,
        ))
        db.commit()
    finally:
        db.close()
    client.post(f"/orgs/{oid}/delete", follow_redirects=False)
    db = dbmod.SessionLocal()
    try:
        assert db.get(Organization, oid) is not None  # still there
    finally:
        db.close()
