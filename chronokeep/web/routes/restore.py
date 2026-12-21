"""Restore: browse snapshots and push selections back to a host."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from ...config import get_settings
from ...db import get_db
from ...engine import restore as restore_engine
from ...engine import rotation, ssh
from ...models import Role, role_at_least
from ..deps import load_source, require_user, templates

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
    source = load_source(db, user, source_id, need=Role.operator)
    root = get_settings().storage_dir / source.dest_subdir
    snapshots = rotation.list_snapshots(root)
    snapshot = snapshot or (snapshots[0] if snapshots else None)
    try:
        entries = restore_engine.browse(source, snapshot, path) if snapshot else []
    except ValueError as exc:
        # A tampered or stale snapshot/path query (traversal, bad name) — fail
        # closed with a clean 400 rather than a 500.
        raise HTTPException(status_code=400, detail=f"Invalid snapshot or path: {exc}") from exc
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


def _same_host(a: str, b: str) -> bool:
    """Whether two host strings name the same host after normalisation, so an
    IPv6 address matches with or without brackets. Invalid input never matches."""
    try:
        return ssh.validate_ssh_host(a) == ssh.validate_ssh_host(b)
    except ValueError:
        return False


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
    user=Depends(require_user),
    db: Session = Depends(get_db),
):
    source = load_source(db, user, source_id, need=Role.operator)
    # An operator may only push a snapshot back to the source's own host, and
    # never with --delete. Restoring to an arbitrary host or wiping the target
    # is destructive / cross-host, so it takes admin on the source's org.
    is_org_admin = role_at_least(user.role_for(source.organization_id), Role.admin)
    if not is_org_admin and (
        not _same_host(dest_host, source.ssh_host) or delete == "on"
    ):
        raise HTTPException(
            status_code=403,
            detail="Restoring to another host or with --delete requires admin on this org",
        )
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
