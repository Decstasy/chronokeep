"""Source CRUD, connectivity test, and manual run trigger."""

from __future__ import annotations

import re
from datetime import UTC

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ... import crypto, scheduler
from ...db import get_db
from ...engine import ssh
from ...models import AuthMethod, Group, Organization, Role, Source
from ...schedule import is_valid_cron
from ...settings_keys import DEFAULTS
from ..deps import (
    admin_org_ids,
    load_source,
    require_any_admin,
    require_user,
    templates,
)

router = APIRouter()


def _default_org_id(db: Session) -> int:
    org = db.scalar(select(Organization).order_by(Organization.id).limit(1))
    if org is None:  # fresh install with no migration data — seed one
        org = Organization(name="Default", slug="default", settings_json={})
        db.add(org)
        db.flush()
    return org.id


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or "source"


def _unique_value(db: Session, column, base: str) -> str:
    """``base``, suffixed -2, -3, … until no source uses that value for ``column``."""
    base = base or "source"
    candidate, n = base, 1
    while db.scalar(select(Source.id).where(column == candidate)):
        n += 1
        candidate = f"{base}-{n}"
    return candidate


def _lines(text: str) -> list[str]:
    return [ln.strip() for ln in (text or "").splitlines() if ln.strip()]


def _generate_key(source: Source) -> None:
    private_pem, public_line = ssh.generate_keypair(comment=source.slug or "chronokeep")
    source.ssh_public_key = public_line
    source.secret_enc = crypto.encrypt(private_pem)


def _apply_auth(source: Source, auth: AuthMethod, form: dict) -> None:
    """Set up the (encrypted) secret material for the chosen auth method."""
    if auth == AuthMethod.key:
        if not source.ssh_public_key:
            _generate_key(source)  # first time
        elif form.get("regenerate_key") == "on":
            # Keep the outgoing keypair as a restorable "previous" (undo).
            source.prev_secret_enc = source.secret_enc
            source.prev_ssh_public_key = source.ssh_public_key
            _generate_key(source)
    elif auth == AuthMethod.password:
        had_key = source.ssh_public_key is not None
        source.ssh_public_key = None
        new_pw = (form.get("ssh_password") or "").strip()
        if new_pw:
            source.secret_enc = crypto.encrypt(new_pw)
        elif had_key:
            source.secret_enc = None  # was key auth — drop the stale private key
        # otherwise keep the existing encrypted password (edit without change)
    else:  # agent — nothing stored
        source.ssh_public_key = None
        source.secret_enc = None


def _set_inherited(source: Source, key: str, value) -> None:
    """Record ``value`` as a host override, or clear it so the key inherits from
    group/org/global when it just equals the built-in default. Keeping defaults
    out of ``settings_json`` is what lets inheritance work (e.g. a blank SSH
    options field must fall through to the fleet-wide value, not pin ``None``)."""
    if value == DEFAULTS[key]:
        source.clear_override(key)
    else:
        source.set_override(key, value)


def _override_or_inherit(source: Source, key: str, raw, coerce) -> None:
    """Honour the form's "leave blank to inherit" contract for a scalar field.

    A blank field clears the host override (inherit from group/org/global); any
    value is stored as an explicit host override **even when it equals the global
    default**. This is what lets a host pin e.g. port 22 over an org that sets
    2222 — ``_set_inherited`` can't, because it drops anything equal to the
    default, so a value matching the default always fell through to inheritance.
    """
    s = raw.strip() if isinstance(raw, str) else raw
    if s in (None, ""):
        source.clear_override(key)
    else:
        source.set_override(key, coerce(s))


def _check_group(db: Session, group_id: int | None, org_id: int) -> None:
    """A host's group must live in the host's own org."""
    if group_id is None:
        return
    g = db.get(Group, group_id)
    if g is None or g.org_id != org_id:
        raise HTTPException(status_code=400, detail="Group does not belong to that organization")


def _apply_form(source: Source, form: dict, *, is_global_admin: bool) -> None:
    source.name = form["name"].strip()
    if not source.slug:
        source.slug = _slugify(source.name)
    # dest_subdir is system-assigned (the slug). Only a global admin may point a
    # source at a custom storage path — an overwrite / cross-tenant vector.
    if is_global_admin:
        source.dest_subdir = (
            (form.get("dest_subdir") or "").strip() or source.dest_subdir or source.slug
        )
    elif not source.dest_subdir:
        source.dest_subdir = source.slug
    source.enabled = form.get("enabled") == "on"
    source.ssh_host = ssh.validate_ssh_host(form["ssh_host"])
    source.auth_method = AuthMethod(form.get("auth_method") or "key")
    _apply_auth(source, source.auth_method, form)
    bw = int(form["bandwidth_limit_kbps"]) if form.get("bandwidth_limit_kbps") else None
    _override_or_inherit(source, "ssh_port", form.get("ssh_port"), int)
    _override_or_inherit(source, "ssh_user", form.get("ssh_user"), ssh.validate_ssh_user)
    _set_inherited(source, "include_paths", _lines(form.get("include_paths", "")))
    _set_inherited(source, "exclude_patterns", _lines(form.get("exclude_patterns", "")))
    # one_file_system is a genuine tri-state (inherit / on / off): an explicit
    # "off" must be able to override an inherited "on", so it can't go through
    # _set_inherited (which would treat off == default and clear the override).
    ofs = form.get("one_file_system", "")
    if ofs == "on":
        source.set_override("one_file_system", True)
    elif ofs == "off":
        source.set_override("one_file_system", False)
    else:
        source.clear_override("one_file_system")
    _override_or_inherit(source, "retention", form.get("retention"), lambda v: max(1, int(v)))
    # schedule_cron is a tri-state like one_file_system: an empty/absent field means
    # "inherit" (the builder disables the input when its Inherit box is ticked), while
    # an explicit value must pin even when it equals the default — otherwise a host in
    # a group scheduled 03:00 couldn't be set back to the default 02:00.
    cron = (form.get("schedule_cron") or "").strip()
    if not cron:
        source.clear_override("schedule_cron")
    elif not is_valid_cron(cron):
        raise ValueError(
            f"{cron!r} is not a valid 5-field cron expression (minute hour day month weekday)."
        )
    else:
        source.set_override("schedule_cron", cron)
    _set_inherited(source, "bandwidth_limit_kbps", bw)
    _override_or_inherit(source, "timeout_seconds", form.get("timeout_seconds"), int)
    # Privileged (code-exec / transport) keys: only a global admin may change them.
    # For everyone else the fields aren't rendered, so a blank submit must NOT wipe
    # whatever a global admin set — leave the existing overrides untouched.
    if is_global_admin:
        _set_inherited(source, "extra_rsync_args", _lines(form.get("extra_rsync_args", "")))
        _set_inherited(source, "extra_ssh_options", (form.get("extra_ssh_options") or "").strip())
        _set_inherited(source, "pre_hook", (form.get("pre_hook") or "").strip() or None)
        _set_inherited(source, "post_hook", (form.get("post_hook") or "").strip() or None)


def _form_context(db: Session, user, source) -> dict:
    """Orgs/groups the user may pick from, plus the inherited (host-layer-removed)
    effective settings so the form can show them as placeholders — the host
    fields then display the *raw* override (blank = inherit), not the resolved
    value, so saving a host in a group no longer silently pins the group's value."""
    from ...settings_resolve import _global_layer, resolve

    allowed = admin_org_ids(user)  # None = global admin (any org)
    oq = select(Organization).order_by(Organization.name)
    gq = select(Group).order_by(Group.name)
    if allowed is not None:
        oq = oq.where(Organization.id.in_(allowed or {-1}))
        gq = gq.where(Group.org_id.in_(allowed or {-1}))
    orgs = db.execute(oq).scalars().all()
    groups = db.execute(gq).scalars().all()

    if source is not None and source.id is not None:
        org_settings = source.organization.settings_json if source.organization else None
        chain = (
            [g.settings_json for g in source.group.ancestor_chain()] if source.group else []
        )
        inherited = resolve({}, org=org_settings, groups=chain, global_overrides=_global_layer())
        raw = source.settings_json or {}
    else:
        inherited = resolve({}, global_overrides=_global_layer())
        raw = {}
    return {"orgs": orgs, "groups": groups, "inherited": inherited, "raw": raw}


@router.get("/schedule/preview", response_class=HTMLResponse)
def schedule_preview(request: Request, cron: str = "", user=Depends(require_user)):
    """Live feedback for the schedule builder: the next few local run times for a
    cron expression, or a clear 'invalid' note. No DB access; the authoritative
    firing times come from croniter so the preview can't drift from the scheduler."""
    from datetime import datetime

    from ...schedule import is_valid_cron, upcoming

    cron = (cron or "").strip()
    valid = bool(cron) and is_valid_cron(cron)
    runs = upcoming(cron, datetime.now(UTC), 3) if valid else []
    return templates.TemplateResponse(
        request,
        "partials/schedule_preview.html",
        {"request": request, "cron": cron, "valid": valid, "runs": runs},
    )


def _form_error(request: Request, user, source, db: Session, message: str) -> HTMLResponse:
    """Re-render the source form with a validation error (HTTP 400)."""
    return templates.TemplateResponse(
        request,
        "source_form.html",
        {
            "request": request,
            "user": user,
            "source": source,
            "AuthMethod": AuthMethod,
            "error": message,
            **_form_context(db, user, source),
        },
        status_code=400,
    )


@router.get("/sources/new", response_class=HTMLResponse)
def new_source(
    request: Request, user=Depends(require_any_admin), db: Session = Depends(get_db)
):
    return templates.TemplateResponse(
        request,
        "source_form.html",
        {
            "request": request,
            "user": user,
            "source": None,
            "AuthMethod": AuthMethod,
            **_form_context(db, user, None),
        },
    )


@router.post("/sources")
async def create_source(
    request: Request, user=Depends(require_any_admin), db: Session = Depends(get_db)
):
    form = dict(await request.form())
    org_id = int(form.get("organization_id") or _default_org_id(db))
    admin_orgs = admin_org_ids(user)  # None = global admin (any org)
    if admin_orgs is not None and org_id not in admin_orgs:
        raise HTTPException(status_code=403, detail="You can't create sources in that organization")
    gid = form.get("group_id")
    group_id = int(gid) if gid else None
    _check_group(db, group_id, org_id)
    source = Source(slug="")
    source.slug = _unique_value(db, Source.slug, _slugify(form["name"]))
    source.organization_id = org_id
    source.group_id = group_id
    try:
        _apply_form(source, form, is_global_admin=user.is_admin)
    except ValueError as e:
        return _form_error(request, user, None, db, str(e))
    # dest_subdir is the on-disk path; keep it unique across orgs so no two
    # sources ever share (and recycle/restore) the same directory.
    source.dest_subdir = _unique_value(db, Source.dest_subdir, source.dest_subdir)
    db.add(source)
    db.commit()
    scheduler.upsert_job(source)
    return RedirectResponse(f"/sources/{source.id}", status_code=302)


@router.get("/sources/{source_id:int}/edit", response_class=HTMLResponse)
def edit_source(
    source_id: int,
    request: Request,
    user=Depends(require_user),
    db: Session = Depends(get_db),
):
    source = load_source(db, user, source_id, need=Role.admin)
    return templates.TemplateResponse(
        request,
        "source_form.html",
        {
            "request": request,
            "user": user,
            "source": source,
            "AuthMethod": AuthMethod,
            **_form_context(db, user, source),
        },
    )


@router.post("/sources/{source_id:int}")
async def update_source(
    source_id: int,
    request: Request,
    user=Depends(require_user),
    db: Session = Depends(get_db),
):
    source = load_source(db, user, source_id, need=Role.admin)
    form = dict(await request.form())
    # A moving a host between orgs needs admin on both the old and the new org.
    new_org = form.get("organization_id")
    if new_org and int(new_org) != source.organization_id:
        admin_orgs = admin_org_ids(user)
        if admin_orgs is not None and int(new_org) not in admin_orgs:
            raise HTTPException(status_code=403, detail="You can't move a source to that organization")
        source.organization_id = int(new_org)
    if "group_id" in form:
        gid = form.get("group_id")
        group_id = int(gid) if gid else None
        _check_group(db, group_id, source.organization_id)
        source.group_id = group_id
    try:
        _apply_form(source, form, is_global_admin=user.is_admin)
    except ValueError as e:
        db.rollback()
        source = load_source(db, user, source_id, need=Role.admin)
        return _form_error(request, user, source, db, str(e))
    db.commit()
    scheduler.upsert_job(source)
    return RedirectResponse(f"/sources/{source_id}", status_code=302)


@router.post("/sources/{source_id:int}/delete")
def delete_source(source_id: int, user=Depends(require_user), db: Session = Depends(get_db)):
    """Delete a source AND its stored backups. Only allowed when disabled."""
    import shutil

    from sqlalchemy import select

    from ...config import get_settings
    from ...models import BackupRun, RunStatus

    source = load_source(db, user, source_id, need=Role.admin)
    # Guards (the UI enforces the first two too, but never trust the client):
    if source.enabled:
        return RedirectResponse(f"/sources/{source_id}", status_code=302)
    running = db.execute(
        select(BackupRun).where(
            BackupRun.source_id == source_id, BackupRun.status == RunStatus.running
        )
    ).first()
    if running:
        return RedirectResponse(f"/sources/{source_id}", status_code=302)

    storage_root = get_settings().storage_dir.resolve()
    target = (storage_root / source.dest_subdir).resolve()

    # Only delete the tree if it's genuinely inside the storage root AND no other
    # source shares, contains, or sits under the same directory.
    safe_to_rmtree = storage_root in target.parents
    if safe_to_rmtree:
        for other in db.execute(select(Source).where(Source.id != source_id)).scalars():
            other_dir = (storage_root / other.dest_subdir).resolve()
            if other_dir == target or other_dir in target.parents or target in other_dir.parents:
                safe_to_rmtree = False
                break

    scheduler.remove_job(source_id)
    db.delete(source)
    db.commit()
    if safe_to_rmtree:
        shutil.rmtree(target, ignore_errors=True)
    return RedirectResponse("/", status_code=302)


@router.post("/sources/{source_id:int}/run")
def run_source(source_id: int, user=Depends(require_user), db: Session = Depends(get_db)):
    load_source(db, user, source_id, need=Role.operator)
    scheduler.run_now(source_id)
    return RedirectResponse(f"/sources/{source_id}", status_code=302)


@router.post("/sources/{source_id:int}/abort")
def abort_source_run(source_id: int, user=Depends(require_user), db: Session = Depends(get_db)):
    """Abort the in-progress run for this source."""
    from sqlalchemy import select

    from ...engine import runner
    from ...models import BackupRun, RunStatus

    load_source(db, user, source_id, need=Role.operator)
    run = db.execute(
        select(BackupRun)
        .where(BackupRun.source_id == source_id, BackupRun.status == RunStatus.running)
        .order_by(BackupRun.started_at.desc())
    ).scalars().first()
    if run is not None:
        runner.abort_run(run.id)
    return RedirectResponse(f"/sources/{source_id}", status_code=302)


@router.post("/sources/{source_id:int}/key/restore")
def restore_key(source_id: int, user=Depends(require_user), db: Session = Depends(get_db)):
    """Swap the current and previous keypair — undoes a mis-clicked regenerate.

    It's a swap (not a one-way restore), so clicking again redoes it.
    """
    source = load_source(db, user, source_id, need=Role.admin)
    if source.prev_ssh_public_key:
        source.secret_enc, source.prev_secret_enc = source.prev_secret_enc, source.secret_enc
        source.ssh_public_key, source.prev_ssh_public_key = (
            source.prev_ssh_public_key,
            source.ssh_public_key,
        )
        db.commit()
    return RedirectResponse(f"/sources/{source_id}", status_code=302)


@router.post("/sources/{source_id:int}/test", response_class=HTMLResponse)
def test_source(
    source_id: int,
    request: Request,
    user=Depends(require_user),
    db: Session = Depends(get_db),
):
    source = load_source(db, user, source_id, need=Role.operator)
    import os
    import subprocess

    from ... import appsettings

    # Validate the effective identity before it reaches ssh-keyscan / ssh: an
    # inherited or legacy value beginning with '-' would be read as an option.
    try:
        host = ssh.validate_ssh_host(source.ssh_host)
        login = ssh.validate_ssh_user(source.ssh_user)
    except ValueError as exc:
        return templates.TemplateResponse(
            request,
            "_test_result.html",
            {"request": request, "ok": False, "pinned": False, "detail": str(exc)},
        )

    pinned = ssh.pin_host_key(host, source.ssh_port)
    transport = ssh.build_transport(
        source.auth_method,
        source.secret_enc,
        source.ssh_port,
        appsettings.effective_ssh_options(source),
    )
    cmd = [*transport.argv(), f"{login}@{host}", "echo", "chronokeep-ok"]
    if transport.password:
        cmd = ["sshpass", "-e", *cmd]
    env = dict(os.environ)
    if transport.password:
        env["SSHPASS"] = transport.password
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=25, env=env)
        ok = res.returncode == 0 and "chronokeep-ok" in res.stdout
        detail = res.stdout + res.stderr
    except Exception as exc:  # noqa: BLE001
        ok, detail = False, repr(exc)
    finally:
        transport.cleanup()
    return templates.TemplateResponse(
        request,
        "_test_result.html",
        {"request": request, "ok": ok, "pinned": pinned, "detail": detail.strip()},
    )
