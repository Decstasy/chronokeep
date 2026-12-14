"""Dashboard overview, run history, run detail."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ... import scheduler
from ...config import get_settings
from ...db import get_db
from ...engine import rotation, ssh
from ...models import BackupRun, RunStatus, Source
from ..deps import require_user, templates

router = APIRouter()


def _storage_used(source: Source) -> int | None:
    root = get_settings().storage_dir / source.dest_subdir
    if not root.exists():
        return None
    total = 0
    seen: set[int] = set()
    for p in root.rglob("*"):
        try:
            st = p.lstat()
        except OSError:
            continue
        if st.st_ino in seen:  # count each inode once — reflects real hardlink usage
            continue
        seen.add(st.st_ino)
        total += st.st_size
    return total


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
    rows = []
    summary = {"fresh": 0, "run": 0, "warn": 0, "fail": 0}
    for s in sources:
        last = db.execute(
            select(BackupRun)
            .where(BackupRun.source_id == s.id)
            .order_by(BackupRun.started_at.desc())
            .limit(1)
        ).scalar_one_or_none()
        snaps = len(rotation.list_snapshots(get_settings().storage_dir / s.dest_subdir))
        state, label = _health(s, last)
        running = state == "running"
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
            }
        )
        if state == "healthy":
            summary["fresh"] += 1
        elif state == "running":
            summary["run"] += 1
        elif state == "overdue":
            summary["warn"] += 1
        elif state == "failed":
            summary["fail"] += 1
    recent = (
        db.execute(select(BackupRun).order_by(BackupRun.started_at.desc()).limit(12))
        .scalars()
        .all()
    )
    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {"user": user, "rows": rows, "recent": recent, "fleet_sum": summary, "active": "dashboard"},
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
    pub = source.ssh_public_key
    authorized_line = ssh.authorized_keys_line(pub) if pub else None
    used = _storage_used(source)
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
        },
    )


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
