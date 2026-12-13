"""SQLAlchemy engine / session wiring (SQLite, swappable for Postgres)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from .config import get_settings

_settings = get_settings()

engine = create_engine(
    _settings.database_url,
    connect_args={"check_same_thread": False},
    future=True,
)


@event.listens_for(engine, "connect")
def _set_sqlite_pragmas(dbapi_conn, _record):  # noqa: ANN001
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@contextmanager
def session_scope() -> Iterator[Session]:
    """Transactional session for use in engine/scheduler code."""
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def get_db() -> Iterator[Session]:
    """FastAPI dependency."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    from . import models  # noqa: F401  (register mappers)

    models.Base.metadata.create_all(engine)
    _ensure_columns()


def _ensure_columns() -> None:
    """Tiny forward-only migration: add columns introduced after a DB existed.

    SQLite can't ALTER away columns, and we have no migration framework yet, so
    we additively patch the ``sources`` table rather than require a fresh DB.
    """
    wanted = {"secret_enc": "TEXT", "ssh_public_key": "TEXT"}
    with engine.begin() as conn:
        existing = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(sources)")}
        for col, col_type in wanted.items():
            if col not in existing:
                conn.exec_driver_sql(f"ALTER TABLE sources ADD COLUMN {col} {col_type}")
