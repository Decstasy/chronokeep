"""Restore: browse snapshots and push selections back to a host."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from ...config import get_settings
from ...db import get_db
from ...engine import restore as restore_engine
from ...engine import rotation
from ...models import Source
from ..deps import require_admin, require_user, templates

router = APIRouter()


@router.get("/sources/{source_id:int}/restore", response_class=HTMLResponse)
def restore_browse(
    source_id: int,
    request: Request,
    snapshot: str | None = Query(None),
    path: str = Query(""),
    user=Depends(require_user),
    db: Session = Depends(get_db),
):
    source = db.get(Source, source_id)
    if source is None:
        return HTMLResponse("Not found", status_code=404)
    root = get_settings().storage_dir / source.dest_subdir
    snapshots = rotation.list_snapshots(root)
    snapshot = snapshot or (snapshots[0] if snapshots else None)
    entries = restore_engine.browse(source, snapshot, path) if snapshot else []
    parent = path.rsplit("/", 1)[0] if "/" in path else ""
    return templates.TemplateResponse(
        request,
        "restore.html",
        {
            "request": request,
            "user": user,
            "source": source,
            "snapshots": snapshots,
            "snapshot": snapshot,
            "path": path,
            "parent": parent,
            "entries": entries,
        },
    )


@router.post("/sources/{source_id:int}/restore", response_class=HTMLResponse)
def restore_run(
    source_id: int,
    request: Request,
    snapshot: str = Form(...),
    subpath: str = Form(""),
    dest_host: str = Form(...),
    dest_user: str = Form(...),
    dest_path: str = Form(...),
    port: int = Form(22),
    delete: str = Form(""),
    dry_run: str = Form("on"),
    user=Depends(require_admin),
    db: Session = Depends(get_db),
):
    source = db.get(Source, source_id)
    if source is None:
        return HTMLResponse("Not found", status_code=404)
    try:
        res = restore_engine.restore_to_host(
            source,
            snapshot,
            subpath,
            dest_host,
            dest_user,
            dest_path,
            port=port,
            delete=(delete == "on"),
            dry_run=(dry_run == "on"),
        )
    except ValueError as exc:
        return templates.TemplateResponse(
            request,
            "_restore_result.html",
            {"request": request, "ok": False, "dry_run": dry_run == "on", "output": str(exc)},
        )
    return templates.TemplateResponse(
        request,
        "_restore_result.html",
        {
            "request": request,
            "ok": res.returncode == 0,
            "dry_run": dry_run == "on",
            "output": (res.stdout + "\n" + res.stderr).strip()[-12000:],
        },
    )
