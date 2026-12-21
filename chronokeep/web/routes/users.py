"""User & role management — global-administrator only.

Memberships grant a role (admin/operator/viewer) over one organization, or
globally when the org is left blank. A user's global super-admin flag is the
``is_admin`` column; for LDAP users it's controlled by the directory and reset
on each login, so it can't be toggled here. A last-admin guard keeps the
instance from locking itself out.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...db import get_db
from ...models import AuthSource, Membership, Organization, Role, User
from ..deps import require_admin, templates

router = APIRouter()


def _active_admins(db: Session) -> int:
    return db.scalar(
        select(func.count(User.id)).where(User.is_admin.is_(True), User.is_active.is_(True))
    )


def _is_last_admin(db: Session, target: User) -> bool:
    """True if demoting/deactivating/deleting ``target`` would leave no admin."""
    return target.is_admin and target.is_active and _active_admins(db) <= 1


@router.get("/users", response_class=HTMLResponse)
def users_index(request: Request, user=Depends(require_admin), db: Session = Depends(get_db)):
    users = db.execute(select(User).order_by(User.username)).scalars().all()
    orgs = db.execute(select(Organization).order_by(Organization.name)).scalars().all()
    org_name = {o.id: o.name for o in orgs}
    return templates.TemplateResponse(
        request,
        "users.html",
        {
            "user": user,
            "active": "users",
            "users": users,
            "orgs": orgs,
            "org_name": org_name,
            "roles": [r.value for r in Role],
            "me": user.id,
        },
    )


@router.post("/users")
async def create_user(
    request: Request, user=Depends(require_admin), db: Session = Depends(get_db)
):
    from ...auth.service import create_local_user

    form = dict(await request.form())
    username = (form.get("username") or "").strip()
    password = form.get("password") or ""
    if not username or len(password) < 8:
        raise HTTPException(status_code=400, detail="Username and an 8+ char password are required")
    if db.scalar(select(User).where(User.username == username)):
        raise HTTPException(status_code=400, detail="That username is taken")
    create_local_user(db, username, password, is_admin=form.get("is_admin") == "on")
    db.commit()
    return RedirectResponse("/users", status_code=302)


@router.post("/users/{user_id:int}/admin")
def toggle_admin(user_id: int, user=Depends(require_admin), db: Session = Depends(get_db)):
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Not found")
    if target.auth_source == AuthSource.ldap:
        raise HTTPException(status_code=400, detail="LDAP controls this user's admin flag")
    if target.is_admin and _is_last_admin(db, target):
        return RedirectResponse("/users", status_code=302)  # refuse: last admin
    target.is_admin = not target.is_admin
    db.commit()
    return RedirectResponse("/users", status_code=302)


@router.post("/users/{user_id:int}/active")
def toggle_active(user_id: int, user=Depends(require_admin), db: Session = Depends(get_db)):
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Not found")
    if target.is_active and _is_last_admin(db, target):
        return RedirectResponse("/users", status_code=302)  # refuse: last admin
    target.is_active = not target.is_active
    db.commit()
    return RedirectResponse("/users", status_code=302)


@router.post("/users/{user_id:int}/memberships")
async def add_membership(
    user_id: int, request: Request, user=Depends(require_admin), db: Session = Depends(get_db)
):
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Not found")
    form = dict(await request.form())
    try:
        role = Role(form.get("role") or "")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Unknown role") from exc
    org_raw = form.get("org_id") or ""
    org_id = int(org_raw) if org_raw else None  # blank = global grant
    if org_id is not None and db.get(Organization, org_id) is None:
        raise HTTPException(status_code=400, detail="No such organization")
    db.add(Membership(user_id=user_id, org_id=org_id, role=role))
    db.commit()
    return RedirectResponse("/users", status_code=302)


@router.post("/users/{user_id:int}/memberships/{membership_id:int}/delete")
def remove_membership(
    user_id: int, membership_id: int, user=Depends(require_admin), db: Session = Depends(get_db)
):
    m = db.get(Membership, membership_id)
    if m is not None and m.user_id == user_id:
        db.delete(m)
        db.commit()
    return RedirectResponse("/users", status_code=302)


@router.post("/users/{user_id:int}/delete")
def delete_user(user_id: int, user=Depends(require_admin), db: Session = Depends(get_db)):
    target = db.get(User, user_id)
    if target is None or target.id == user.id:  # never delete yourself
        return RedirectResponse("/users", status_code=302)
    if _is_last_admin(db, target):
        return RedirectResponse("/users", status_code=302)
    db.delete(target)  # cascades memberships
    db.commit()
    return RedirectResponse("/users", status_code=302)
