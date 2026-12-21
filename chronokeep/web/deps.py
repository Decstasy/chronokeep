"""Shared web dependencies: templates, current-user, admin guard."""

from __future__ import annotations

from datetime import UTC
from pathlib import Path

from fastapi import Depends, HTTPException, Request, status
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import BackupRun, Role, Source, User, role_at_least

TEMPLATE_DIR = Path(__file__).parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATE_DIR))


def _fmt_bytes(n: int | None) -> str:
    if n is None:
        return "—"
    val = float(n)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB", "PiB"):
        if val < 1024 or unit == "PiB":
            return f"{val:.1f} {unit}" if unit != "B" else f"{int(val)} B"
        val /= 1024
    return f"{val:.1f} PiB"


def _fmt_rate(bps: float | None) -> str:
    if not bps:
        return "—"
    return _fmt_bytes(int(bps)) + "/s"


def _group(n: int | None) -> str:
    """Thousands-grouped integer, e.g. 1234567 -> '1,234,567'."""
    if n is None:
        return "—"
    return f"{n:,}"


def _localtime(dt, fmt: str = "%b %d · %H:%M") -> str:
    """Render a datetime in the server's local timezone.

    Run timestamps are stored UTC-naive and schedules are evaluated in local
    time, so every displayed time is normalized to local here — one place, so
    "next run" and "last run" always read in the same clock the user set.
    """
    if dt is None:
        return "—"

    from ..schedule import local_tz

    aware = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt
    return aware.astimezone(local_tz()).strftime(fmt)


templates.env.filters["filesizeformat_bin"] = _fmt_bytes
templates.env.filters["rate"] = _fmt_rate
templates.env.filters["intgroup"] = _group
templates.env.filters["localtime"] = _localtime


def current_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    uid = request.session.get("user_id")
    if not uid:
        return None
    user = db.get(User, uid)
    if user is None or not user.is_active:
        request.session.clear()
        return None
    return user


def require_user(user: User | None = Depends(current_user)) -> User:
    if user is None:
        raise HTTPException(status_code=status.HTTP_302_FOUND, headers={"Location": "/login"})
    return user


def require_admin(user: User = Depends(require_user)) -> User:
    """Global super-administrator only (orgs, users, global settings)."""
    if not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Administrator access required")
    return user


# --- RBAC scope + per-source choke points -------------------------------------
#
# Out-of-scope access returns 404, not 403, so one tenant can't probe another's
# source/run ids by status code. Every route that touches a specific source or
# run goes through load_source / load_run; fleet-wide lists filter by the org
# set these helpers return.


def admin_org_ids(user: User) -> set[int] | None:
    """Orgs the user may administer. ``None`` means every org (a global grant)."""
    if user.is_admin:
        return None
    ids: set[int] = set()
    for m in user.memberships:
        if m.role == Role.admin:
            if m.org_id is None:
                return None
            ids.add(m.org_id)
    return ids


def visible_org_ids(user: User) -> set[int] | None:
    """Orgs the user can see at all. ``None`` means every org (a global grant)."""
    if user.is_admin:
        return None
    ids: set[int] = set()
    for m in user.memberships:
        if m.org_id is None:
            return None
        ids.add(m.org_id)
    return ids


def load_source(db: Session, user: User, source_id: int, need: Role = Role.viewer) -> Source:
    """Fetch a source the user may access at ``need`` level, else 404."""
    src = db.get(Source, source_id)
    if src is None or not role_at_least(user.role_for(src.organization_id), need):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    return src


def load_run(db: Session, user: User, run_id: int, need: Role = Role.viewer) -> BackupRun:
    """Fetch a run whose source the user may access at ``need`` level, else 404."""
    run = db.get(BackupRun, run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    src = db.get(Source, run.source_id)
    if src is None or not role_at_least(user.role_for(src.organization_id), need):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    return run


def require_any_admin(user: User = Depends(require_user)) -> User:
    """Admin of at least one org (or global). Gate for 'create a source'."""
    ids = admin_org_ids(user)
    if ids is None or ids:
        return user
    raise HTTPException(status.HTTP_403_FORBIDDEN, "Administrator access required")
