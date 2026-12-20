"""Dashboard overview, run history, run detail."""

from __future__ import annotations

import shutil
from datetime import datetime

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ... import scheduler
from ...config import get_settings
from ...db import get_db
from ...engine import rotation, runner, ssh
from ...models import BackupRun, RunStatus, Source
from ..deps import require_admin, require_user, templates

router = APIRouter()


def _fleet_signature(db: Session) -> str:
    """A compact fingerprint of fleet run-state: changes when a run starts,
    finishes, or is queued. The dashboard polls /fleet/pulse and reloads only
    when this differs, so search/sort/filter (kept in the URL) survive."""
    sub = select(func.max(BackupRun.id)).group_by(BackupRun.source_id)
    latest = db.execute(
        select(BackupRun.source_id, BackupRun.id, BackupRun.status).where(BackupRun.id.in_(sub))
    ).all()
    parts = [f"{sid}:{rid}:{st.value}" for sid, rid, st in latest]
    for sid in db.execute(select(Source.id)).scalars():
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




def _health(source: Source, last: BackupRun | None) -> tuple[str, str]:
    """(state, label) where state ∈ healthy|running|overdue|failed|idle."""
    if not source.enabled:
        return "idle", "disabled"
    if last is None:
        return "idle", "no runs yet"
    if last.status == RunStatus.running:
        return "running", "running"
    if last.status == RunStatus.failed:
        return "failed", "failed"
    if last.status == RunStatus.aborted:
        return "idle", "aborted"
    if last.status == RunStatus.partial:
        return "overdue", "partial"
    # success: overdue if we've sailed past the previous scheduled fire
    try:
        from croniter import croniter

        prev_fire = croniter(source.schedule_cron, datetime.utcnow()).get_prev(datetime)
        started = last.started_at
        if started.tzinfo is not None:
            started = started.replace(tzinfo=None)
        if started < prev_fire:
            return "overdue", "overdue"
    except Exception:  # noqa: BLE001
        pass
    return "healthy", "healthy"


@router.get("/", response_class=HTMLResponse)
def dashboard(request: Request, user=Depends(require_user), db: Session = Depends(get_db)):
    sources = db.execute(select(Source).order_by(Source.name)).scalars().all()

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

    rows = []
    summary = {"fresh": 0, "run": 0, "warn": 0, "fail": 0, "idle": 0}
    total_used = 0
    for s in sources:
        last = last_by_src.get(s.id)
        snaps = len(rotation.list_snapshots(get_settings().storage_dir / s.dest_subdir))
        state, label = _health(s, last)
        running = state == "running"
        if s.storage_bytes:
            total_used += s.storage_bytes
        ok_ts = last_ok.get(s.id)
        rows.append(
            {
                "source": s,
                "last": last,
                "next": scheduler.next_run_time(s.id),
                "snapshots": snaps,
                "state": state,
                "label": label,
                "running": running,
                "filled": min(snaps, s.retention),
                "total": s.retention,
                "used": s.storage_bytes,
                "ok_ts": ok_ts,
                "ok_epoch": int(ok_ts.timestamp()) if ok_ts else 0,
            }
        )
        key = {"healthy": "fresh", "running": "run", "overdue": "warn", "failed": "fail"}.get(
            state, "idle"
        )
        summary[key] += 1

    try:
        du = shutil.disk_usage(get_settings().storage_dir)
        disk = {"free": du.free, "total": du.total}
    except OSError:
        disk = None

    recent = (
        db.execute(select(BackupRun).order_by(BackupRun.started_at.desc()).limit(12))
        .scalars()
        .all()
    )
    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            "user": user,
            "rows": rows,
            "recent": recent,
            "fleet_sum": summary,
            "total_used": total_used,
            "disk": disk,
            "active": "dashboard",
            "pulse": _fleet_signature(db),
        },
    )


@router.get("/sources/{source_id:int}", response_class=HTMLResponse)
def source_detail(
    source_id: int,
    request: Request,
    user=Depends(require_user),
    db: Session = Depends(get_db),
):
    source = db.get(Source, source_id)
    if source is None:
        return HTMLResponse("Not found", status_code=404)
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
    state, label = _health(source, last)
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
            "next": scheduler.next_run_time(source_id),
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
        },
    )


@router.post("/sources/{source_id:int}/recompute-size")
def recompute_size(
    source_id: int,
    user=Depends(require_admin),
    db: Session = Depends(get_db),
):
    source = db.get(Source, source_id)
    if source is not None:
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
    run = db.get(BackupRun, run_id)
    if run is None:
        return HTMLResponse("Not found", status_code=404)
    return templates.TemplateResponse(
        request,
        "run_detail.html",
        {"user": user, "run": run},
    )


@router.get("/fleet/pulse", response_class=PlainTextResponse)
def fleet_pulse(user=Depends(require_user), db: Session = Depends(get_db)):
    return PlainTextResponse(_fleet_signature(db))


@router.get("/runs/{run_id:int}/progress", response_class=HTMLResponse)
def run_progress(
    run_id: int, request: Request, user=Depends(require_user), db: Session = Depends(get_db)
):
    run = db.get(BackupRun, run_id)
    if run is None:
        return HTMLResponse("Not found", status_code=404)
    if run.status != RunStatus.running:
        return HTMLResponse("", headers={"HX-Refresh": "true"})  # done → show final page
    return _progress_fragment(request, run, f"/runs/{run_id}/progress")


@router.get("/sources/{source_id:int}/progress", response_class=HTMLResponse)
def source_progress(
    source_id: int, request: Request, user=Depends(require_user), db: Session = Depends(get_db)
):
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
