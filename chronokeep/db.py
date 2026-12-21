"""SQLAlchemy engine / session wiring (SQLite, swappable for Postgres).

Schema is owned by Alembic (``chronokeep/migrations``). :func:`init_db` applies
migrations at startup; the app never calls ``create_all``.
"""

from __future__ import annotations

import datetime as _dt
import sqlite3 as _sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import create_engine, event, inspect
from sqlalchemy.orm import Session, sessionmaker

from .config import get_settings

# Python 3.12 deprecated sqlite3's built-in datetime/date adapters. Register
# explicit ones (ISO 8601, space separator) so a raw datetime bound to the DB
# serializes in the format SQLAlchemy's SQLite DATETIME reader expects — no
# deprecation warning, no behaviour change.
_sqlite3.register_adapter(_dt.datetime, lambda v: v.isoformat(sep=" "))
_sqlite3.register_adapter(_dt.date, _dt.date.isoformat)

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


_MIGRATIONS_DIR = Path(__file__).parent / "migrations"

# Columns added to `sources` across the pre-Alembic life of the app. Used only
# to bridge a database that predates migrations up to the initial revision.
_LEGACY_SOURCE_COLUMNS = {
    "secret_enc": "TEXT",
    "ssh_public_key": "TEXT",
    "prev_secret_enc": "TEXT",
    "prev_ssh_public_key": "TEXT",
}


def _alembic_config():
    from alembic.config import Config

    cfg = Config()
    cfg.set_main_option("script_location", str(_MIGRATIONS_DIR))
    cfg.set_main_option("sqlalchemy.url", get_settings().database_url)
    return cfg


def init_db() -> None:
    """Bring the database schema up to date (idempotent)."""
    from alembic import command

    from . import models  # noqa: F401  (register mappers / import side effects)

    tables = set(inspect(engine).get_table_names())
    cfg = _alembic_config()

    if "alembic_version" not in tables and "sources" in tables:
        # Database predates Alembic: additively patch it to the *initial* revision's
        # schema and stamp it there, so the upgrade below applies every later
        # migration normally.
        from alembic.script import ScriptDirectory

        _bridge_legacy_columns()
        base = ScriptDirectory.from_config(cfg).get_bases()[0]
        command.stamp(cfg, base)

    command.upgrade(cfg, "head")


def _bridge_legacy_columns() -> None:
    with engine.begin() as conn:
        existing = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(sources)")}
        for col, col_type in _LEGACY_SOURCE_COLUMNS.items():
            if col not in existing:
                conn.exec_driver_sql(f"ALTER TABLE sources ADD COLUMN {col} {col_type}")
