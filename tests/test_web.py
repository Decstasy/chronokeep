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


def test_source_save_rejects_option_injection_host(client):
    """A host like '-oProxyCommand=…' would be read as an ssh option on every
    backup run — the save path must reject it (CodeQL py/command-line-injection)."""
    client.post(
        "/setup",
        data={"username": "admin", "password": "sup3rsecret!", "password2": "sup3rsecret!"},
        follow_redirects=False,
    )
    base = {
        "name": "Evil", "ssh_host": "-oProxyCommand=touch /tmp/pwn", "ssh_port": "22",
        "ssh_user": "backup", "auth_method": "key", "include_paths": "/etc",
        "retention": "3", "schedule_cron": "0 2 * * *",
    }
    r = client.post("/sources", data=base, follow_redirects=False)
    # The form is re-rendered with the error (HTTP 400), not redirected to a new source.
    assert r.status_code == 400
    assert "Invalid SSH host" in r.text
    assert "location" not in {k.lower() for k in r.headers}


def test_test_ssh_route_rejects_legacy_bad_identity(client, db_session):
    """Even if a source predates the save-time checks (bad value written straight
    to the DB), the Test SSH route must refuse it instead of handing '-o…' to
    ssh — and return a result, not a 500."""
    import re

    from chronokeep.models import Source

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
    r = client.post("/sources", data=base, follow_redirects=False)
    sid = int(re.search(r"/sources/(\d+)", r.headers["location"]).group(1))

    src = db_session.get(Source, sid)
    src.set_override("ssh_user", "-oProxyCommand=touch /tmp/x")  # bypasses form validation
    db_session.commit()

    r = client.post(f"/sources/{sid}/test")
    assert r.status_code == 200
    assert "Invalid SSH user" in r.text


def test_restore_browse_rejects_crafted_snapshot_and_path(client):
    """A tampered ?snapshot= / ?path= must fail closed with a 400, not a 500."""
    import re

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
    r = client.post("/sources", data=base, follow_redirects=False)
    sid = int(re.search(r"/sources/(\d+)", r.headers["location"]).group(1))

    # cross-tenant-style snapshot name (path separators)
    assert client.get(f"/sources/{sid}/restore", params={"snapshot": "../../etc"}).status_code == 400
    # subpath traversal under an otherwise single-component snapshot name
    assert (
        client.get(
            f"/sources/{sid}/restore", params={"snapshot": "snap", "path": "../../etc"}
        ).status_code
        == 400
    )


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
        "ssh_port": "", "ssh_user": "backup", "auth_method": "key",
        "include_paths": "/etc", "retention": "7",
        # schedule_cron omitted: an absent field must inherit, not freeze a default
        "extra_ssh_options": "",  # blank -> should inherit, not override with None
    }
    r = client.post("/sources", data=base, follow_redirects=False)
    sid = int(re.search(r"/sources/(\d+)", r.headers["location"]).group(1))

    with SessionLocal() as db:
        src = db.get(Source, sid)
        assert "extra_ssh_options" not in src.settings_json  # no override pinned
        assert src.extra_ssh_options == "-o ProxyJump=bastion"  # inherited global
        # a blank field inherits — no override frozen
        assert "ssh_port" not in src.settings_json
        assert "schedule_cron" not in src.settings_json


def test_host_can_pin_default_port_over_nondefault_org(client, db_session):
    """Regression: an org overrides ssh_port to a non-default (2222). A host that
    sets port 22 (the global default) must *pin* 22, not fall through to the org's
    2222. Previously an entered value equal to the default was dropped."""
    import re

    from chronokeep.db import SessionLocal
    from chronokeep.models import Organization, Source
    from chronokeep.settings_resolve import resolve_source

    client.post(
        "/setup",
        data={"username": "admin", "password": "sup3rsecret!", "password2": "sup3rsecret!"},
        follow_redirects=False,
    )
    org = db_session.query(Organization).first()
    org.settings_json = {**(org.settings_json or {}), "ssh_port": 2222}
    db_session.commit()
    oid = org.id

    common = {
        "ssh_user": "backup", "auth_method": "key", "include_paths": "/etc",
        "retention": "7", "organization_id": str(oid),
    }
    # host pins the default 22 over the org's 2222
    r = client.post(
        "/sources",
        data={**common, "name": "pinned", "ssh_host": "a.test", "ssh_port": "22"},
        follow_redirects=False,
    )
    pinned_id = int(re.search(r"/sources/(\d+)", r.headers["location"]).group(1))
    # host leaves port blank -> inherits the org's 2222
    r = client.post(
        "/sources",
        data={**common, "name": "inheriting", "ssh_host": "b.test", "ssh_port": ""},
        follow_redirects=False,
    )
    inherit_id = int(re.search(r"/sources/(\d+)", r.headers["location"]).group(1))

    with SessionLocal() as db:
        pinned = db.get(Source, pinned_id)
        assert pinned.settings_json.get("ssh_port") == 22  # explicit override stored
        assert resolve_source(pinned)["ssh_port"] == 22  # effective = 22, not 2222

        inheriting = db.get(Source, inherit_id)
        assert "ssh_port" not in (inheriting.settings_json or {})  # nothing pinned
        assert resolve_source(inheriting)["ssh_port"] == 2222  # inherits the org value


def test_progress_and_pulse_endpoints(client):
    from datetime import UTC, datetime

    from chronokeep.db import SessionLocal
    from chronokeep.engine import runner
    from chronokeep.models import BackupRun, RunStatus, RunTrigger

    client.post("/setup", data={"username":"admin","password":"sup3rsecret!","password2":"sup3rsecret!"},
                follow_redirects=False)
    client.post("/sources", data={"name":"Node","enabled":"on","ssh_host":"n.test","ssh_port":"22",
        "ssh_user":"backup","auth_method":"key","include_paths":"/etc","retention":"7",
        "schedule_cron":"0 2 * * *"}, follow_redirects=False)

    with SessionLocal() as db:
        from chronokeep.models import Source
        sid = db.query(Source).first().id
        run = BackupRun(source_id=sid, trigger=RunTrigger.manual, status=RunStatus.running,
                        started_at=datetime.now(UTC))
        db.add(run)
        db.commit()
        rid = run.id

    # a running run with live progress renders the transferring fragment
    runner._progress[rid] = {"phase":"transferring","pct":42,"bytes":40000000,
                             "rate":"12.3MB/s","elapsed":"0:00:11","files":3,
                             "chk_remaining":120,"chk_total":500}
    try:
        r = client.get(f"/runs/{rid}/progress")
        assert r.status_code == 200
        assert "Transferring" in r.text and "42%" in r.text and "left to check" in r.text
        # source-scoped endpoint finds the running run too
        assert "Transferring" in client.get(f"/sources/{sid}/progress").text
    finally:
        runner._progress.pop(rid, None)

    # once finished, the fragment tells htmx to reload the page
    with SessionLocal() as db:
        db.get(BackupRun, rid).status = RunStatus.success
        db.commit()
    r = client.get(f"/runs/{rid}/progress")
    assert r.status_code == 200 and r.headers.get("HX-Refresh") == "true"

    # pulse returns a signature string and changes with run state
    assert client.get("/fleet/pulse").status_code == 200
    assert f"{sid}:{rid}:success" in client.get("/fleet/pulse").text


def test_run_now_shows_queued_before_the_row_exists(client):
    """The gap right after 'Run now': the BackupRun row may not exist yet, but
    the source page must still show the progress strip and poll."""
    from chronokeep.db import SessionLocal
    from chronokeep.engine import runner
    from chronokeep.models import Source

    client.post("/setup", data={"username":"admin","password":"sup3rsecret!","password2":"sup3rsecret!"},
                follow_redirects=False)
    client.post("/sources", data={"name":"Edge","enabled":"on","ssh_host":"e.test","ssh_port":"22",
        "ssh_user":"backup","auth_method":"key","include_paths":"/etc","retention":"7",
        "schedule_cron":"0 2 * * *"}, follow_redirects=False)
    with SessionLocal() as db:
        sid = db.query(Source).first().id

    runner.mark_requested(sid)
    try:
        assert 'class="run-progress' in client.get(f"/sources/{sid}").text
        assert "Queued" in client.get(f"/sources/{sid}/progress").text
    finally:
        runner._requested.discard(sid)

    # with no run and nothing requested, the strip is gone and the fragment reloads
    assert 'class="run-progress' not in client.get(f"/sources/{sid}").text
    assert client.get(f"/sources/{sid}/progress").headers.get("HX-Refresh") == "true"


def test_finishing_phase_label(client):
    from datetime import UTC, datetime

    from chronokeep.db import SessionLocal
    from chronokeep.engine import runner
    from chronokeep.models import BackupRun, RunStatus, RunTrigger, Source

    client.post("/setup", data={"username":"admin","password":"sup3rsecret!","password2":"sup3rsecret!"},
                follow_redirects=False)
    client.post("/sources", data={"name":"N","enabled":"on","ssh_host":"n.test","ssh_port":"22",
        "ssh_user":"backup","auth_method":"key","include_paths":"/etc","retention":"7",
        "schedule_cron":"0 2 * * *"}, follow_redirects=False)
    with SessionLocal() as db:
        sid = db.query(Source).first().id
        run = BackupRun(source_id=sid, trigger=RunTrigger.manual, status=RunStatus.running,
                        started_at=datetime.now(UTC))
        db.add(run)
        db.commit()
        rid = run.id
    runner._progress[rid] = {"phase": "finishing"}
    try:
        body = client.get(f"/runs/{rid}/progress").text
        assert "Finishing" in body and "Queued" not in body
    finally:
        runner._progress.pop(rid, None)
