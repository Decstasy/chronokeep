"""Alembic migrations: fresh install and the legacy (pre-Alembic) bridge."""

from __future__ import annotations

import sqlalchemy as sa

from chronokeep import db as dbmod
from chronokeep import models

NEW_SOURCE_COLUMNS = {"secret_enc", "ssh_public_key", "prev_secret_enc", "prev_ssh_public_key"}


def _wipe():
    models.Base.metadata.drop_all(dbmod.engine)
    with dbmod.engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")


def test_fresh_database_is_built_by_migrations(clean_db):
    _wipe()
    dbmod.init_db()

    insp = sa.inspect(dbmod.engine)
    names = set(insp.get_table_names())
    assert {"sources", "users", "backup_runs", "settings", "alembic_version"} <= names
    # stamped at a concrete revision
    with dbmod.engine.connect() as conn:
        version = conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar()
    assert version


def test_legacy_database_is_bridged_then_stamped(clean_db):
    # Simulate a pre-Alembic DB: the tables a real old install had, but without the
    # columns added since and without alembic_version. The bridge stamps the initial
    # revision as applied, so every 0001-era table must already exist (later
    # migrations ALTER them — 0002 touches sources, 0003 touches backup_runs).
    _wipe()
    with dbmod.engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE sources (id INTEGER PRIMARY KEY, name TEXT, slug TEXT, secret_ref TEXT)"
        )
        conn.exec_driver_sql("CREATE TABLE backup_runs (id INTEGER PRIMARY KEY, source_id INTEGER)")
        conn.exec_driver_sql("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT)")
        conn.exec_driver_sql("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")

    dbmod.init_db()

    insp = sa.inspect(dbmod.engine)
    cols = {c["name"] for c in insp.get_columns("sources")}
    assert NEW_SOURCE_COLUMNS <= cols  # bridged in
    assert "alembic_version" in insp.get_table_names()  # stamped


def test_init_db_is_idempotent(clean_db):
    dbmod.init_db()
    dbmod.init_db()  # second call must be a no-op, not an error
    assert "alembic_version" in sa.inspect(dbmod.engine).get_table_names()
