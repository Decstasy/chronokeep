"""Organization and group management (nested groups, inheritable overrides).

Creating/deleting an organization is a global-admin action. Everything inside
an org — its settings, its groups, nesting — is open to an admin of that org.
Group/host settings inherit org -> group chain -> host, so whenever an org or
group override changes we reschedule every host in that org (a superset of the
affected hosts; cheap and always correct).
"""

from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ... import scheduler
from ...db import get_db
from ...models import Group, Organization, Role, Source, role_at_least
from ...settings_keys import KEYS, PRIVILEGED, validate_overrides
from ..deps import admin_org_ids, require_admin, require_user, templates

router = APIRouter()

_LIST_KEYS = {"include_paths", "exclude_patterns", "extra_rsync_args"}


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or "item"


def _lines(text: str) -> list[str]:
    return [ln.strip() for ln in (text or "").splitlines() if ln.strip()]


def _reschedule_org(db: Session, org_id: int) -> None:
    """Re-resolve + reschedule every host in the org (inheritable cron may have
    changed)."""
    for s in db.execute(select(Source).where(Source.organization_id == org_id)).scalars():
        s.clear_resolved()
        scheduler.upsert_job(s)


def _load_org_admin(db: Session, user, org_id: int) -> Organization:
    org = db.get(Organization, org_id)
    if org is None or not role_at_least(user.role_for(org_id), Role.admin):
        raise HTTPException(status_code=404, detail="Not found")
    return org


def _load_group_admin(db: Session, user, group_id: int) -> Group:
    g = db.get(Group, group_id)
    if g is None or not role_at_least(user.role_for(g.org_id), Role.admin):
        raise HTTPException(status_code=404, detail="Not found")
    return g


def _overrides_from_form(form: dict, *, is_global_admin: bool, existing: dict | None = None) -> dict:
    """Build a clean override map from a settings form. A blank field means
    'inherit' (the key is omitted); booleans use an explicit inherit/on/off
    select so an unchecked box can't masquerade as 'inherit'. Privileged keys a
    global admin set are preserved verbatim when a non-global admin saves (their
    form doesn't render those fields, so a plain save must not drop them)."""
    raw: dict = {}
    for key in KEYS:
        if key.privileged and not is_global_admin:
            continue  # field isn't rendered; never touch it
        name = key.name
        if key.kind == "bool":
            v = form.get(name, "")
            if v in ("on", "off"):
                raw[name] = v == "on"
        elif key.name in _LIST_KEYS:
            lines = _lines(form.get(name, ""))
            if lines:
                raw[name] = lines
        else:
            v = (form.get(name) or "").strip()
            if v != "":
                raw[name] = v
    clean = validate_overrides(raw, is_global_admin=is_global_admin)
    if not is_global_admin and existing:
        for name in PRIVILEGED:
            if name in existing:
                clean[name] = existing[name]
    return clean


def _host_counts(db: Session, org_id: int) -> dict[int | None, int]:
    """group_id -> host count for one org (None key = ungrouped)."""
    rows = db.execute(
        select(Source.group_id, func.count(Source.id))
        .where(Source.organization_id == org_id)
        .group_by(Source.group_id)
    ).all()
    return {gid: n for gid, n in rows}


def _group_forest(groups: list[Group]) -> list[tuple[Group, int]]:
    """Flatten groups into (group, depth) in parent-before-child order."""
    by_parent: dict[int | None, list[Group]] = {}
    for g in groups:
        by_parent.setdefault(g.parent_id, []).append(g)
    out: list[tuple[Group, int]] = []

    def walk(parent_id: int | None, depth: int) -> None:
        for g in sorted(by_parent.get(parent_id, []), key=lambda x: x.name.lower()):
            out.append((g, depth))
            walk(g.id, depth + 1)

    walk(None, 0)
    # include any orphaned-by-cycle groups not reached from a root
    seen = {g.id for g, _ in out}
    for g in groups:
        if g.id not in seen:
            out.append((g, 0))
    return out


# --- organizations ------------------------------------------------------------


@router.get("/orgs", response_class=HTMLResponse)
def orgs_index(request: Request, user=Depends(require_user), db: Session = Depends(get_db)):
    if not user.can_create_sources:  # admin of at least one org (or global)
        raise HTTPException(status_code=403, detail="Administrator access required")
    allowed = admin_org_ids(user)  # None = all
    q = select(Organization).order_by(Organization.name)
    if allowed is not None:
        q = q.where(Organization.id.in_(allowed or {-1}))
    orgs = db.execute(q).scalars().all()
    cards = []
    for org in orgs:
        groups = db.execute(select(Group).where(Group.org_id == org.id)).scalars().all()
        counts = _host_counts(db, org.id)
        cards.append(
            {
                "org": org,
                "forest": _group_forest(groups),
                "counts": counts,
                "hosts": sum(counts.values()),
                "ungrouped": counts.get(None, 0),
            }
        )
    return templates.TemplateResponse(
        request,
        "orgs.html",
        {"user": user, "active": "orgs", "cards": cards, "is_global": user.is_admin},
    )


@router.post("/orgs")
async def create_org(
    request: Request, user=Depends(require_admin), db: Session = Depends(get_db)
):
    form = dict(await request.form())
    name = (form.get("name") or "").strip()
    if not name:
        return RedirectResponse("/orgs", status_code=302)
    slug = _slugify(name)
    if db.scalar(select(Organization).where(Organization.slug == slug)):
        slug = f"{slug}-{db.scalar(select(func.count(Organization.id))) + 1}"
    org = Organization(name=name, slug=slug, settings_json={})
    db.add(org)
    db.commit()
    return RedirectResponse(f"/orgs/{org.id}", status_code=302)


@router.post("/orgs/{org_id:int}")
async def save_org(
    org_id: int, request: Request, user=Depends(require_user), db: Session = Depends(get_db)
):
    org = _load_org_admin(db, user, org_id)
    form = dict(await request.form())
    name = (form.get("name") or "").strip()
    if name:
        org.name = name
    try:
        org.settings_json = _overrides_from_form(
            form, is_global_admin=user.is_admin, existing=org.settings_json or {}
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    _reschedule_org(db, org_id)
    return RedirectResponse(f"/orgs/{org_id}", status_code=302)


@router.post("/orgs/{org_id:int}/groups")
async def create_group(
    org_id: int, request: Request, user=Depends(require_user), db: Session = Depends(get_db)
):
    _load_org_admin(db, user, org_id)
    form = dict(await request.form())
    name = (form.get("name") or "").strip()
    if not name:
        return RedirectResponse(f"/orgs/{org_id}", status_code=302)
    parent_id = form.get("parent_id")
    pid = int(parent_id) if parent_id else None
    if pid is not None:
        parent = db.get(Group, pid)
        if parent is None or parent.org_id != org_id:
            raise HTTPException(status_code=400, detail="Parent group must be in this org")
    group = Group(org_id=org_id, name=name, slug=_slugify(name), parent_id=pid, settings_json={})
    db.add(group)
    db.commit()
    return RedirectResponse(f"/groups/{group.id}", status_code=302)


@router.get("/groups/{group_id:int}", response_class=HTMLResponse)
def group_detail(
    group_id: int, request: Request, user=Depends(require_user), db: Session = Depends(get_db)
):
    group = _load_group_admin(db, user, group_id)
    # candidate parents: same-org groups that aren't this group or its descendants
    siblings = db.execute(
        select(Group).where(Group.org_id == group.org_id, Group.id != group_id)
    ).scalars().all()
    blocked = {g.id for g in siblings if group_id in {a.id for a in g.ancestor_chain()}}
    parents = [g for g in siblings if g.id not in blocked]
    counts = _host_counts(db, group.org_id)
    hosts = db.execute(
        select(Source).where(Source.group_id == group_id).order_by(Source.name)
    ).scalars().all()
    return templates.TemplateResponse(
        request,
        "group_form.html",
        {
            "user": user,
            "active": "orgs",
            "group": group,
            "overrides": group.settings_json or {},
            "parents": sorted(parents, key=lambda g: g.name.lower()),
            "hosts": hosts,
            "hosts_here": counts.get(group_id, 0),
            "children": db.scalar(
                select(func.count(Group.id)).where(Group.parent_id == group_id)
            ),
            "KEYS": KEYS,
            "is_global": user.is_admin,
        },
    )


@router.post("/groups/{group_id:int}")
async def save_group(
    group_id: int, request: Request, user=Depends(require_user), db: Session = Depends(get_db)
):
    group = _load_group_admin(db, user, group_id)
    form = dict(await request.form())
    name = (form.get("name") or "").strip()
    if name:
        group.name = name
    # parent change: same org, not self, not a descendant (no cycles)
    if "parent_id" in form:
        parent_id = form.get("parent_id")
        pid = int(parent_id) if parent_id else None
        if pid is not None:
            parent = db.get(Group, pid)
            if parent is None or parent.org_id != group.org_id:
                raise HTTPException(status_code=400, detail="Parent must be in the same org")
            if pid == group_id or group_id in {a.id for a in parent.ancestor_chain()}:
                raise HTTPException(status_code=400, detail="That parent would create a cycle")
        group.parent_id = pid
    try:
        group.settings_json = _overrides_from_form(
            form, is_global_admin=user.is_admin, existing=group.settings_json or {}
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    _reschedule_org(db, group.org_id)
    return RedirectResponse(f"/groups/{group_id}", status_code=302)


@router.post("/groups/{group_id:int}/hosts/{source_id:int}/remove")
def remove_host_from_group(
    group_id: int,
    source_id: int,
    user=Depends(require_user),
    db: Session = Depends(get_db),
):
    """Detach a host from this group: it becomes ungrouped and inherits the org
    directly. Settings/schedule may change, so re-resolve and reschedule it."""
    _load_group_admin(db, user, group_id)  # admin-of-org guard (raises 404 otherwise)
    source = db.get(Source, source_id)
    if source is None or source.group_id != group_id:
        raise HTTPException(status_code=404, detail="Not found")
    source.group_id = None
    source.clear_resolved()
    db.commit()
    scheduler.upsert_job(source)
    return RedirectResponse(f"/groups/{group_id}", status_code=302)


@router.post("/groups/{group_id:int}/delete")
def delete_group(group_id: int, user=Depends(require_user), db: Session = Depends(get_db)):
    group = _load_group_admin(db, user, group_id)
    org_id = group.org_id
    has_children = db.scalar(select(func.count(Group.id)).where(Group.parent_id == group_id))
    has_hosts = db.scalar(select(func.count(Source.id)).where(Source.group_id == group_id))
    if has_children or has_hosts:
        # refuse: reparenting would silently change effective settings/schedules
        return RedirectResponse(f"/groups/{group_id}", status_code=302)
    db.delete(group)
    db.commit()
    return RedirectResponse(f"/orgs/{org_id}", status_code=302)


@router.get("/orgs/{org_id:int}", response_class=HTMLResponse)
def org_detail(
    org_id: int, request: Request, user=Depends(require_user), db: Session = Depends(get_db)
):
    org = _load_org_admin(db, user, org_id)
    groups = db.execute(select(Group).where(Group.org_id == org_id)).scalars().all()
    counts = _host_counts(db, org_id)
    return templates.TemplateResponse(
        request,
        "org_detail.html",
        {
            "user": user,
            "active": "orgs",
            "org": org,
            "overrides": org.settings_json or {},
            "forest": _group_forest(groups),
            "counts": counts,
            "KEYS": KEYS,
            "is_global": user.is_admin,
        },
    )


@router.post("/orgs/{org_id:int}/delete")
def delete_org(org_id: int, user=Depends(require_admin), db: Session = Depends(get_db)):
    org = db.get(Organization, org_id)
    if org is None:
        return RedirectResponse("/orgs", status_code=302)
    has_hosts = db.scalar(
        select(func.count(Source.id)).where(Source.organization_id == org_id)
    )
    n_orgs = db.scalar(select(func.count(Organization.id)))
    if has_hosts or n_orgs <= 1:
        # refuse: would orphan hosts, or leave no org to attach new hosts to
        return RedirectResponse(f"/orgs/{org_id}", status_code=302)
    db.delete(org)  # cascades to groups + memberships
    db.commit()
    return RedirectResponse("/orgs", status_code=302)
