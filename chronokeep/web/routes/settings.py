"""Global, admin-editable settings (SSH defaults, log retention)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from ... import appsettings
from ..deps import require_admin, templates

router = APIRouter()


@router.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, user=Depends(require_admin)):
    return templates.TemplateResponse(
        request,
        "settings.html",
        {
            "request": request,
            "user": user,
            "active": "settings",
            "ssh_options": appsettings.get("ssh_options"),
            "log_retention_runs": appsettings.get("log_retention_runs"),
        },
    )


@router.post("/settings")
def settings_save(
    request: Request,
    ssh_options: str = Form(""),
    log_retention_runs: str = Form("0"),
    user=Depends(require_admin),
):
    appsettings.set_value("ssh_options", ssh_options.strip())
    try:
        keep = max(0, int(log_retention_runs or 0))
    except ValueError:
        keep = 0
    appsettings.set_value("log_retention_runs", str(keep))
    return RedirectResponse("/settings", status_code=302)
