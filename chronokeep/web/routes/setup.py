"""First-run setup: create the bootstrap admin. SSH keys are per-source."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from ...auth.service import any_admin_exists, create_local_user
from ...db import get_db
from ..deps import templates

router = APIRouter()


@router.get("/setup", response_class=HTMLResponse)
def setup_page(request: Request, db: Session = Depends(get_db)):
    if any_admin_exists(db):
        return RedirectResponse("/", status_code=302)
    return templates.TemplateResponse(request, "setup.html", {"request": request})


@router.post("/setup")
def setup_submit(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    password2: str = Form(...),
    db: Session = Depends(get_db),
):
    if any_admin_exists(db):
        return RedirectResponse("/", status_code=302)
    if password != password2 or len(password) < 10:
        return templates.TemplateResponse(
            request,
            "setup.html",
            {"request": request, "error": "Passwords must match and be at least 10 characters."},
            status_code=400,
        )
    user = create_local_user(db, username, password, is_admin=True)
    db.commit()
    request.session["user_id"] = user.id
    return RedirectResponse("/", status_code=302)
