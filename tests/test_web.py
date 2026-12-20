"""End-to-end web flow through the FastAPI app with a real TestClient."""

from __future__ import annotations

import re


def test_healthz_is_open(client):
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_unbootstrapped_redirects_to_setup(client):
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"] == "/setup"


def test_setup_rejects_mismatched_password(client):
    r = client.post(
        "/setup",
        data={"username": "admin", "password": "longenough1", "password2": "different1"},
        follow_redirects=False,
    )
    assert r.status_code == 400


def test_full_admin_flow(client):
    # 1. bootstrap the admin
    r = client.post(
        "/setup",
        data={"username": "admin", "password": "sup3rsecret!", "password2": "sup3rsecret!"},
        follow_redirects=False,
    )
    assert r.status_code == 302 and r.headers["location"] == "/"

    # 2. dashboard now reachable (session cookie held by client)
    r = client.get("/")
    assert r.status_code == 200
    assert "CHRONOKEEP" in r.text  # console wordmark in the top bar

    # 3. the "new source" form must render — regression guard: the literal
    # /sources/new route must not be shadowed by /sources/{source_id:int}.
    r = client.get("/sources/new")
    assert r.status_code == 200
    assert "Add source" in r.text

    # 4. create a source
    r = client.post(
        "/sources",
        data={
            "name": "Acme Web",
            "enabled": "on",
            "ssh_host": "web.acme.test",
            "ssh_port": "22",
            "ssh_user": "backup",
            "auth_method": "key",
            "include_paths": "/etc\n/var/www",
            "exclude_patterns": "*.tmp",
            "retention": "5",
            "schedule_cron": "0 3 * * *",
        },
        follow_redirects=False,
    )
    assert r.status_code == 302
    sid = int(re.search(r"/sources/(\d+)", r.headers["location"]).group(1))

    # 4. detail page reflects the config
    r = client.get(f"/sources/{sid}")
    assert r.status_code == 200
    assert "Acme Web" in r.text
    assert "web.acme.test" in r.text
    # a dedicated per-host key was generated and the operator can see what to install
    assert "Configure on the remote host" in r.text
    assert "ssh-ed25519" in r.text

    # 5. edit form renders, and it shows up on the dashboard
    assert client.get(f"/sources/{sid}/edit").status_code == 200
    assert "Acme Web" in client.get("/").text

    # 6. edit changes retention
    r = client.post(
        f"/sources/{sid}",
        data={
            "name": "Acme Web",
            "enabled": "on",
            "ssh_host": "web.acme.test",
            "ssh_port": "22",
            "ssh_user": "backup",
            "auth_method": "key",
            "include_paths": "/etc",
            "exclude_patterns": "",
            "retention": "10",
            "schedule_cron": "0 3 * * *",
        },
        follow_redirects=False,
    )
    assert r.status_code == 302
    # detail stat card renders "<snapshots> / <retention>"
    assert "/ 10" in client.get(f"/sources/{sid}").text  # retention updated

    # 7. logout drops the session
    r = client.get("/logout", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/login"
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/login"


def test_regenerate_key_is_reversible(client):
    import re

    client.post(
        "/setup",
        data={"username": "admin", "password": "sup3rsecret!", "password2": "sup3rsecret!"},
        follow_redirects=False,
    )
    base = {
        "name": "Acme", "enabled": "on", "ssh_host": "h.test", "ssh_port": "22",
        "ssh_user": "backup", "auth_method": "key", "include_paths": "/etc",
        "retention": "5", "schedule_cron": "0 2 * * *",
    }
    r = client.post("/sources", data=base, follow_redirects=False)
    sid = int(re.search(r"/sources/(\d+)", r.headers["location"]).group(1))

    def current_key(text):
        return re.search(r"ssh-ed25519 \S+", text).group(0)

    k1 = current_key(client.get(f"/sources/{sid}").text)

    # regenerate (as on the edit form)
    client.post(f"/sources/{sid}", data={**base, "regenerate_key": "on"}, follow_redirects=False)
    page2 = client.get(f"/sources/{sid}").text
    k2 = current_key(page2)
    assert k2 != k1  # a new key is in effect
    assert "Restore previous key" in page2  # undo is offered

    # undo the mis-click
    r = client.post(f"/sources/{sid}/key/restore", follow_redirects=False)
    assert r.status_code == 302
    k3 = current_key(client.get(f"/sources/{sid}").text)
    assert k3 == k1  # back to the original key


def test_login_with_bad_credentials(client):
    client.post(
        "/setup",
        data={"username": "admin", "password": "sup3rsecret!", "password2": "sup3rsecret!"},
        follow_redirects=False,
    )
    client.get("/logout")
    r = client.post(
        "/login",
        data={"username": "admin", "password": "wrong"},
        follow_redirects=False,
    )
    assert r.status_code == 401


def test_delete_is_gated_on_disabled_and_wipes_data(client):
    import re

    from chronokeep.config import get_settings

    client.post(
        "/setup",
        data={"username": "admin", "password": "sup3rsecret!", "password2": "sup3rsecret!"},
        follow_redirects=False,
    )
    base = {
        "name": "Acme", "ssh_host": "h.test", "ssh_port": "22", "ssh_user": "backup",
        "auth_method": "key", "include_paths": "/etc", "retention": "3",
        "schedule_cron": "0 2 * * *",
    }
    r = client.post("/sources", data={**base, "enabled": "on"}, follow_redirects=False)
    sid = int(re.search(r"/sources/(\d+)", r.headers["location"]).group(1))

    sdir = get_settings().storage_dir / "acme"
    (sdir / "2026-01-01T000000").mkdir(parents=True)

    # enabled -> delete refused, source and data survive
    client.post(f"/sources/{sid}/delete", follow_redirects=False)
    assert client.get(f"/sources/{sid}").status_code == 200
    assert sdir.exists()

    # disable (omit enabled), then delete -> gone + data removed
    client.post(f"/sources/{sid}", data=base, follow_redirects=False)
    r = client.post(f"/sources/{sid}/delete", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/"
    assert client.get(f"/sources/{sid}").status_code == 404
    assert not sdir.exists()


def test_settings_page_saves_globals(client):
    client.post(
        "/setup",
        data={"username": "admin", "password": "sup3rsecret!", "password2": "sup3rsecret!"},
        follow_redirects=False,
    )
    client.post(
        "/settings",
        data={"ssh_options": "-o Compression=yes", "log_retention_runs": "50"},
        follow_redirects=False,
    )
    page = client.get("/settings").text
    assert "-o Compression=yes" in page
    assert "50" in page

    from chronokeep import appsettings

    assert appsettings.global_ssh_options() == "-o Compression=yes"
    assert appsettings.log_retention_runs() == 50


def test_blank_ssh_options_in_form_inherits_the_global_value(client):
    """Editing a source with the SSH-options field blank must NOT pin an empty
    override — the host should keep inheriting the fleet-wide ssh_options."""
    from chronokeep import appsettings
    from chronokeep.db import SessionLocal
    from chronokeep.models import Source

    client.post(
        "/setup",
        data={"username": "admin", "password": "sup3rsecret!", "password2": "sup3rsecret!"},
        follow_redirects=False,
    )
    appsettings.set_value("ssh_options", "-o ProxyJump=bastion")
    base = {
        "name": "Edge", "enabled": "on", "ssh_host": "edge.test",
        "ssh_port": "22", "ssh_user": "backup", "auth_method": "key",
        "include_paths": "/etc", "retention": "7", "schedule_cron": "0 2 * * *",
        "extra_ssh_options": "",  # blank -> should inherit, not override with None
    }
    r = client.post("/sources", data=base, follow_redirects=False)
    sid = int(re.search(r"/sources/(\d+)", r.headers["location"]).group(1))

    with SessionLocal() as db:
        src = db.get(Source, sid)
        assert "extra_ssh_options" not in src.settings_json  # no override pinned
        assert src.extra_ssh_options == "-o ProxyJump=bastion"  # inherited global
        # defaults shouldn't be frozen as overrides either
        assert "ssh_port" not in src.settings_json
        assert "schedule_cron" not in src.settings_json
