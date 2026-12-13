"""First-run setup: create the bootstrap admin and generate an SSH key."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from ...auth.service import any_admin_exists, create_local_user
from ...db import get_db
from ...engine import ssh
from ..deps import templates

router = APIRouter()


@router.get("/setup", response_class=HTMLResponse)
def setup_page(request: Request, db: Session = Depends(get_db)):
    if any_admin_exists(db):
        return RedirectResponse("/", status_code=302)
    return templates.TemplateResponse(
        request,
        "setup.html",
        {
            "request": request,
            "key_exists": ssh.key_exists(),
            "public_key": ssh.public_key(),
        },
    )


@router.post("/setup/genkey", response_class=HTMLResponse)
def gen_key(request: Request, db: Session = Depends(get_db)):
    pub = ssh.generate_keypair()
    return templates.TemplateResponse(
        request,
        "_pubkey.html",
        {
            "request": request,
            "public_key": pub,
            "authorized_line": ssh.authorized_keys_line(pub),
        },
    )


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
            {
                "request": request,
                "error": "Passwords must match and be at least 10 characters.",
                "key_exists": ssh.key_exists(),
                "public_key": ssh.public_key(),
            },
            status_code=400,
        )
    if not ssh.key_exists():
        ssh.generate_keypair()
    user = create_local_user(db, username, password, is_admin=True)
    db.commit()
    request.session["user_id"] = user.id
    return RedirectResponse("/", status_code=302)
