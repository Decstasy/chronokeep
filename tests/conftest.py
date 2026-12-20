"""Test fixtures.

Environment is pointed at a throwaway temp dir *before* any ``chronokeep``
module is imported, so the lru-cached settings and the module-level SQLAlchemy
engine bind to the test location.
"""

from __future__ import annotations

import os
import tempfile

_TMP = tempfile.mkdtemp(prefix="chronokeep-test-")
os.environ.setdefault("CHRONOKEEP_DATA_DIR", os.path.join(_TMP, "data"))
os.environ.setdefault("CHRONOKEEP_STORAGE_DIR", os.path.join(_TMP, "backups"))
os.environ.setdefault("CHRONOKEEP_SECRET_KEY", "test-secret-key-0123456789abcdef")

import pytest  # noqa: E402

from chronokeep import db as dbmod  # noqa: E402
from chronokeep import models  # noqa: E402
from chronokeep.config import get_settings  # noqa: E402


@pytest.fixture(autouse=True)
def _no_scheduler(monkeypatch):
    """Keep APScheduler out of the way; we test scheduling logic directly."""
    monkeypatch.setattr("chronokeep.scheduler.start", lambda: None)
    monkeypatch.setattr("chronokeep.scheduler.shutdown", lambda: None)
    monkeypatch.setattr("chronokeep.scheduler.upsert_job", lambda *a, **k: None)
    monkeypatch.setattr("chronokeep.scheduler.remove_job", lambda *a, **k: None)
    monkeypatch.setattr("chronokeep.scheduler.next_run_time", lambda *a, **k: None)
    monkeypatch.setattr("chronokeep.scheduler.get_job", lambda *a, **k: None)


@pytest.fixture
def clean_db():
    import shutil

    settings = get_settings()
    settings.ensure_dirs()
    # Storage + ssh dirs are a shared temp location; wipe them so tests don't
    # leak snapshots or keys into one another.
    for child in settings.storage_dir.iterdir():
        shutil.rmtree(child, ignore_errors=True)
    for child in settings.ssh_dir.iterdir():
        child.unlink()
    # Rebuild the schema the way the app does — through Alembic migrations, not
    # create_all — so every test exercises the real migration path.
    models.Base.metadata.drop_all(dbmod.engine)
    with dbmod.engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")
    dbmod.init_db()
    yield


@pytest.fixture
def db_session(clean_db):
    session = dbmod.SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def client(clean_db):
    from fastapi.testclient import TestClient

    from chronokeep.web.app import app

    with TestClient(app) as c:
        yield c
