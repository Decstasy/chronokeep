"""Source CRUD, connectivity test, and manual run trigger."""

from __future__ import annotations

import re

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from ... import scheduler
from ...db import get_db
from ...engine import ssh
from ...models import AuthMethod, Source
from ..deps import require_admin, require_user, templates

router = APIRouter()


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or "source"


def _lines(text: str) -> list[str]:
    return [ln.strip() for ln in (text or "").splitlines() if ln.strip()]


def _apply_form(source: Source, form: dict) -> None:
    source.name = form["name"].strip()
    if not source.slug:
        source.slug = _slugify(source.name)
    source.dest_subdir = (form.get("dest_subdir") or "").strip() or source.slug
    source.enabled = form.get("enabled") == "on"
    source.ssh_host = form["ssh_host"].strip()
    source.ssh_port = int(form.get("ssh_port") or 22)
    source.ssh_user = (form.get("ssh_user") or "root").strip()
    source.auth_method = AuthMethod(form.get("auth_method") or "key")
    source.secret_ref = (form.get("secret_ref") or "").strip() or None
    source.include_paths = _lines(form.get("include_paths", ""))
    source.exclude_patterns = _lines(form.get("exclude_patterns", ""))
    source.one_file_system = form.get("one_file_system") == "on"
    source.retention = max(1, int(form.get("retention") or 7))
    source.schedule_cron = (form.get("schedule_cron") or "0 2 * * *").strip()
    source.bandwidth_limit_kbps = (
        int(form["bandwidth_limit_kbps"]) if form.get("bandwidth_limit_kbps") else None
    )
    source.timeout_seconds = int(form.get("timeout_seconds") or 21600)
    source.extra_rsync_args = _lines(form.get("extra_rsync_args", ""))
    source.pre_hook = (form.get("pre_hook") or "").strip() or None
    source.post_hook = (form.get("post_hook") or "").strip() or None


@router.get("/sources/new", response_class=HTMLResponse)
def new_source(request: Request, user=Depends(require_admin)):
    return templates.TemplateResponse(
        request,
        "source_form.html",
        {"request": request, "user": user, "source": None, "AuthMethod": AuthMethod},
    )


@router.post("/sources")
async def create_source(
    request: Request, user=Depends(require_admin), db: Session = Depends(get_db)
):
    form = dict(await request.form())
    source = Source(slug="")
    source.slug = _slugify(form["name"])
    _apply_form(source, form)
    db.add(source)
    db.commit()
    scheduler.upsert_job(source)
    return RedirectResponse(f"/sources/{source.id}", status_code=302)


@router.get("/sources/{source_id:int}/edit", response_class=HTMLResponse)
def edit_source(
    source_id: int,
    request: Request,
    user=Depends(require_admin),
    db: Session = Depends(get_db),
):
    source = db.get(Source, source_id)
    if source is None:
        return HTMLResponse("Not found", status_code=404)
    return templates.TemplateResponse(
        request,
        "source_form.html",
        {"request": request, "user": user, "source": source, "AuthMethod": AuthMethod},
    )


@router.post("/sources/{source_id:int}")
async def update_source(
    source_id: int,
    request: Request,
    user=Depends(require_admin),
    db: Session = Depends(get_db),
):
    source = db.get(Source, source_id)
    if source is None:
        return HTMLResponse("Not found", status_code=404)
    _apply_form(source, dict(await request.form()))
    db.commit()
    scheduler.upsert_job(source)
    return RedirectResponse(f"/sources/{source_id}", status_code=302)


@router.post("/sources/{source_id:int}/delete")
def delete_source(source_id: int, user=Depends(require_admin), db: Session = Depends(get_db)):
    source = db.get(Source, source_id)
    if source:
        scheduler.remove_job(source_id)
        db.delete(source)
        db.commit()
    return RedirectResponse("/", status_code=302)


@router.post("/sources/{source_id:int}/run")
def run_source(source_id: int, user=Depends(require_user), db: Session = Depends(get_db)):
    if db.get(Source, source_id):
        scheduler.run_now(source_id)
    return RedirectResponse(f"/sources/{source_id}", status_code=302)


@router.post("/sources/{source_id:int}/test", response_class=HTMLResponse)
def test_source(
    source_id: int,
    request: Request,
    user=Depends(require_user),
    db: Session = Depends(get_db),
):
    source = db.get(Source, source_id)
    if source is None:
        return HTMLResponse("Not found", status_code=404)
    import subprocess

    pinned = ssh.pin_host_key(source.ssh_host, source.ssh_port)
    transport = ssh.ssh_transport_command(
        port=source.ssh_port,
        key_name=None
        if source.auth_method == AuthMethod.agent
        else (source.secret_ref or ssh.DEFAULT_KEY_NAME),
        use_agent=source.auth_method == AuthMethod.agent,
    )
    cmd = [*transport.split(), f"{source.ssh_user}@{source.ssh_host}", "echo", "chronokeep-ok"]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=25)
        ok = res.returncode == 0 and "chronokeep-ok" in res.stdout
        detail = res.stdout + res.stderr
    except Exception as exc:  # noqa: BLE001
        ok, detail = False, repr(exc)
    return templates.TemplateResponse(
        request,
        "_test_result.html",
        {"request": request, "ok": ok, "pinned": pinned, "detail": detail.strip()},
    )
