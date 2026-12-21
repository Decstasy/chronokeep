"""FastAPI application factory."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from .. import scheduler
from ..auth.service import any_admin_exists
from ..config import get_settings
from ..db import init_db, session_scope
from .routes import auth, dashboard, orgs, restore, settings, setup, sources, users

logging.basicConfig(level=logging.INFO)

STATIC_DIR = Path(__file__).parent / "static"
# Paths reachable before an admin exists / before login.
_OPEN_PREFIXES = ("/setup", "/static", "/login", "/healthz")


@asynccontextmanager
async def lifespan(app: FastAPI):  # noqa: ANN001
    from ..engine import runner

    s = get_settings()
    s.ensure_dirs()
    init_db()
    # Nothing can be mid-run at process start; clear rows a crash/restart left
    # stuck as "running" so they don't block new runs forever.
    if n := runner.reconcile_interrupted_runs():
        logging.getLogger("chronokeep").warning("marked %d interrupted run(s) as failed", n)
    scheduler.start()
    yield
    scheduler.shutdown()


def create_app() -> FastAPI:
    s = get_settings()
    # No public API surface: this is a server-rendered admin app, so the
    # interactive docs and OpenAPI schema only disclose the route table.
    app = FastAPI(
        title="Chronokeep",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.add_middleware(
        SessionMiddleware,
        secret_key=s.secret_key,
        max_age=s.session_max_age,
        https_only=s.cookie_secure,
        same_site="lax",
    )
    STATIC_DIR.mkdir(exist_ok=True)
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.middleware("http")
    async def setup_guard(request: Request, call_next):  # noqa: ANN001
        path = request.url.path
        if not path.startswith(_OPEN_PREFIXES):
            with session_scope() as db:
                bootstrapped = any_admin_exists(db)
            if not bootstrapped:
                return RedirectResponse("/setup", status_code=302)
        return await call_next(request)

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    app.include_router(setup.router)
    app.include_router(auth.router)
    app.include_router(dashboard.router)
    app.include_router(sources.router)
    app.include_router(orgs.router)
    app.include_router(users.router)
    app.include_router(restore.router)
    app.include_router(settings.router)
    return app


app = create_app()
