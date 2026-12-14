"""Shared web dependencies: templates, current-user, admin guard."""

from __future__ import annotations

from pathlib import Path

from fastapi import Depends, HTTPException, Request, status
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import User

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


templates.env.filters["filesizeformat_bin"] = _fmt_bytes
templates.env.filters["rate"] = _fmt_rate
templates.env.filters["intgroup"] = _group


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
    if not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Administrator access required")
    return user
