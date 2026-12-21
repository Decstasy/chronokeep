"""Dashboard overview, run history, run detail."""

from __future__ import annotations

import shutil
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ... import schedule, scheduler
from ...config import get_settings
from ...db import get_db
from ...engine import rotation, runner, ssh
from ...models import BackupRun, Group, Organization, Role, RunStatus, Source, role_at_least
from ..deps import (
    load_run,
    load_source,
    require_user,
    templates,
    visible_org_ids,
)

router = APIRouter()


def _fleet_signature(db: Session, visible: set[int] | None) -> str:
    """A compact fingerprint of fleet run-state: changes when a run starts,
    finishes, or is queued. The dashboard polls /fleet/pulse and reloads only
    when this differs, so search/sort/filter (kept in the URL) survive. Scoped
    to the orgs the viewer can see so one tenant's runs can't shift another's."""
    src_q = select(Source.id)
    if visible is not None:
        src_q = src_q.where(Source.organization_id.in_(visible or {-1}))
    src_ids = set(db.execute(src_q).scalars())
    if not src_ids:
        return ""
    sub = (
        select(func.max(BackupRun.id))
        .where(BackupRun.source_id.in_(src_ids))
        .group_by(BackupRun.source_id)
    )
    latest = db.execute(
        select(BackupRun.source_id, BackupRun.id, BackupRun.status).where(BackupRun.id.in_(sub))
    ).all()
    parts = [f"{sid}:{rid}:{st.value}" for sid, rid, st in latest]
    for sid in src_ids:
        if runner.is_requested(sid) or scheduler.get_job(f"manual:{sid}"):  # row not created yet
            parts.append(f"q{sid}")
    return ";".join(sorted(parts))


def _progress_fragment(request: Request, run, poll_url: str):
    prog = runner.progress_for(run.id) if run is not None else None
    return templates.TemplateResponse(
        request,
        "partials/progress.html",
        {"request": request, "run": run, "prog": prog, "poll_url": poll_url},
    )




# Fleet-health states, in triage order (most-urgent first) — drives the chip row
# and the default status sort. See chronokeep.schedule.health_of.
FLEET_STATES = ("failed", "overdue", "aborted", "running", "pending", "healthy", "disabled")


def _group_forest(groups: list[Group]) -> list[tuple[Group, int]]:
    """Flatten groups into (group, depth) in parent-before-child order, for the
    fleet's group filter dropdown."""
    by_parent: dict[int | None, list[Group]] = {}
    for g in groups:
        by_parent.setdefault(g.parent_id, []).append(g)
    out: list[tuple[Group, int]] = []

    def walk(parent_id: int | None, depth: int) -> None:
        for g in sorted(by_parent.get(parent_id, []), key=lambda x: x.name.lower()):
            out.append((g, depth))
            walk(g.id, depth + 1)

    walk(None, 0)
    seen = {g.id for g, _ in out}
    for g in groups:  # any group orphaned by a cycle still appears
        if g.id not in seen:
            out.append((g, 0))
    return out


@router.get("/", response_class=HTMLResponse)
def dashboard(request: Request, user=Depends(require_user), db: Session = Depends(get_db)):
    visible = visible_org_ids(user)
    src_q = select(Source).order_by(Source.name)
    if visible is not None:
        src_q = src_q.where(Source.organization_id.in_(visible or {-1}))
    sources = db.execute(src_q).scalars().all()

    # Orgs/groups the viewer can see, for the fleet filters. The org filter only
    # shows when there's more than one. A row carries its org id and the id chain
    # of its group (self + ancestors), so filtering by a parent group also keeps
    # hosts nested in its children.
    org_q = select(Organization).order_by(Organization.name)
    grp_q = select(Group)
    if visible is not None:
        org_q = org_q.where(Organization.id.in_(visible or {-1}))
        grp_q = grp_q.where(Group.org_id.in_(visible or {-1}))
    orgs = db.execute(org_q).scalars().all()
    groups = db.execute(grp_q).scalars().all()
    grp_by_id = {g.id: g for g in groups}

    def _group_chain(gid: int | None) -> str:
        out: list[str] = []
        seen: set[int] = set()
        cur = grp_by_id.get(gid) if gid else None
        while cur is not None and cur.id not in seen:
            seen.add(cur.id)
            out.append(str(cur.id))
            cur = grp_by_id.get(cur.parent_id)
        return " ".join(out)

    # Latest run per source in two queries (no N+1): the max id per source, then
    # fetch those rows. id is monotonic, so max(id) == most recent run.
    last_ids = dict(
        db.execute(
            select(BackupRun.source_id, func.max(BackupRun.id)).group_by(BackupRun.source_id)
        ).all()
    )
    last_by_src = {
        r.source_id: r
        for r in db.scalars(select(BackupRun).where(BackupRun.id.in_(last_ids.values())))
    }
    # Last *successful* start per source, for the "stale first" triage sort.
    last_ok = dict(
        db.execute(
            select(BackupRun.source_id, func.max(BackupRun.started_at))
            .where(BackupRun.status == RunStatus.success)
            .group_by(BackupRun.source_id)
        ).all()
    )

    now = datetime.now(UTC)
    rows = []
    summary = dict.fromkeys(FLEET_STATES, 0)
    total_used = 0
    for s in sources:
        last = last_by_src.get(s.id)
        snaps = len(rotation.list_snapshots(get_settings().storage_dir / s.dest_subdir))
        health, label = schedule.health_of(s, last, now)
        state = health.value
        running = state == "running"
        if s.storage_bytes:
            total_used += s.storage_bytes
        ok_ts = last_ok.get(s.id)
        rows.append(
            {
                "source": s,
                "last": last,
                "next": schedule.next_fire(s.schedule_cron, now),
                "snapshots": snaps,
                "state": state,
                "label": label,
                "running": running,
                "filled": min(snaps, s.retention),
                "total": s.retention,
                "used": s.storage_bytes,
                "ok_ts": ok_ts,
                "ok_epoch": int(ok_ts.timestamp()) if ok_ts else 0,
                "org_id": s.organization_id,
                "group_ids": _group_chain(s.group_id),
            }
        )
        summary[state] += 1

    try:
        du = shutil.disk_usage(get_settings().storage_dir)
        disk = {"free": du.free, "total": du.total}
    except OSError:
        disk = None

    recent_q = (
        select(BackupRun)
        .join(Source, BackupRun.source_id == Source.id)
        .order_by(BackupRun.started_at.desc())
        .limit(12)
    )
    if visible is not None:
        recent_q = recent_q.where(Source.organization_id.in_(visible or {-1}))
    recent = db.execute(recent_q).scalars().all()
    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            "user": user,
            "rows": rows,
            "recent": recent,
            "fleet_sum": summary,
            "fleet_states": FLEET_STATES,
            "fleet_orgs": orgs,
            "fleet_groups": _group_forest(groups),
            "total_used": total_used,
            "disk": disk,
            "active": "dashboard",
            "pulse": _fleet_signature(db, visible),
        },
    )


@router.get("/sources/{source_id:int}", response_class=HTMLResponse)
def source_detail(
    source_id: int,
    request: Request,
    user=Depends(require_user),
    db: Session = Depends(get_db),
):
    source = load_source(db, user, source_id)
    runs = (
        db.execute(
            select(BackupRun)
            .where(BackupRun.source_id == source_id)
            .order_by(BackupRun.started_at.desc())
            .limit(50)
        )
        .scalars()
        .all()
    )
    root = get_settings().storage_dir / source.dest_subdir
    snapshots = rotation.list_snapshots(root)
    last = runs[0] if runs else None
    health, label = schedule.health_of(source, last, datetime.now(UTC))
    state = health.value
    # Show the live-progress strip while a run is active, or just queued (the
    # run row may not exist yet right after "Run now").
    show_progress = (
        state == "running"
        or runner.is_requested(source_id)
        or scheduler.get_job(f"manual:{source_id}") is not None
    )
    pub = source.ssh_public_key
    authorized_line = ssh.authorized_keys_line(pub) if pub else None
    used = source.storage_bytes  # cached at run end; refresh via the recompute action
    dedup = None
    if used and last and last.total_bytes:
        # logical size of one snapshot ÷ real on-disk bytes for the whole chain
        dedup = (last.total_bytes * len(snapshots)) / used if used else None
    return templates.TemplateResponse(
        request,
        "source_detail.html",
        {
            "user": user,
            "source": source,
            "runs": runs,
            "snapshots": snapshots,
            "next": schedule.next_fire(source.schedule_cron, datetime.now(UTC)),
            "used": used,
            "dedup": dedup,
            "state": state,
            "label": label,
            "last": last,
            "public_key": pub,
            "authorized_line": authorized_line,
            "filled": min(len(snapshots), source.retention),
            "total": source.retention,
            "show_progress": show_progress,
            "can_run": role_at_least(user.role_for(source.organization_id), Role.operator),
            "can_edit": role_at_least(user.role_for(source.organization_id), Role.admin),
        },
    )


@router.post("/sources/{source_id:int}/recompute-size")
def recompute_size(
    source_id: int,
    user=Depends(require_user),
    db: Session = Depends(get_db),
):
    source = load_source(db, user, source_id, need=Role.operator)
    source.storage_bytes = rotation.disk_usage(get_settings().storage_dir / source.dest_subdir)
    db.commit()
    return RedirectResponse(f"/sources/{source_id}", status_code=303)


@router.get("/runs/{run_id:int}", response_class=HTMLResponse)
def run_detail(
    run_id: int,
    request: Request,
    user=Depends(require_user),
    db: Session = Depends(get_db),
):
    run = load_run(db, user, run_id)
    src = db.get(Source, run.source_id)
    can_run = src is not None and role_at_least(
        user.role_for(src.organization_id), Role.operator
    )
    return templates.TemplateResponse(
        request,
        "run_detail.html",
        {"user": user, "run": run, "can_run": can_run},
    )


@router.get("/fleet/pulse", response_class=PlainTextResponse)
def fleet_pulse(user=Depends(require_user), db: Session = Depends(get_db)):
    return PlainTextResponse(_fleet_signature(db, visible_org_ids(user)))


@router.get("/runs/{run_id:int}/progress", response_class=HTMLResponse)
def run_progress(
    run_id: int, request: Request, user=Depends(require_user), db: Session = Depends(get_db)
):
    run = load_run(db, user, run_id)
    if run.status != RunStatus.running:
        return HTMLResponse("", headers={"HX-Refresh": "true"})  # done → show final page
    return _progress_fragment(request, run, f"/runs/{run_id}/progress")


@router.get("/sources/{source_id:int}/progress", response_class=HTMLResponse)
def source_progress(
    source_id: int, request: Request, user=Depends(require_user), db: Session = Depends(get_db)
):
    load_source(db, user, source_id)  # scope guard (404 if not visible)
    run = (
        db.execute(
            select(BackupRun)
            .where(BackupRun.source_id == source_id, BackupRun.status == RunStatus.running)
            .order_by(BackupRun.started_at.desc())
        )
        .scalars()
        .first()
    )
    if run is None:
        # queued: run requested but the row isn't in the DB yet
        if runner.is_requested(source_id) or scheduler.get_job(f"manual:{source_id}"):
            return _progress_fragment(request, None, f"/sources/{source_id}/progress")
        return HTMLResponse("", headers={"HX-Refresh": "true"})  # finished → reload
    return _progress_fragment(request, run, f"/sources/{source_id}/progress")
