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


def test_0007_rebuild_preserves_backup_runs(clean_db):
    """0007 rebuilds `sources` in batch mode (copy + DROP old table). With FK
    enforcement on, that DROP would cascade-delete backup_runs — migrations must
    run with foreign_keys OFF so history survives the upgrade."""
    from alembic import command

    from chronokeep.db import _alembic_config
    from chronokeep.models import (
        AuthMethod,
        BackupRun,
        Organization,
        RunStatus,
        RunTrigger,
        Source,
        utcnow,
    )

    _wipe()
    cfg = _alembic_config()
    command.upgrade(cfg, "8b2d3e4f5a61")  # 0006: before the per-org-name rebuild

    with dbmod.SessionLocal() as db:
        org = db.query(Organization).first()
        src = Source(
            organization_id=org.id, name="web01", slug="web01", dest_subdir="web01",
            ssh_host="h", ssh_port=22, ssh_user="u", auth_method=AuthMethod.key,
            retention=7, schedule_cron="0 2 * * *", timeout_seconds=3600, enabled=True,
            include_paths=["/etc"], exclude_patterns=[], one_file_system=False, extra_rsync_args=[],
        )
        db.add(src)
        db.flush()
        db.add_all(
            BackupRun(source_id=src.id, trigger=RunTrigger.manual, status=RunStatus.success,
                      started_at=utcnow(), log="")
            for _ in range(3)
        )
        db.commit()

    command.upgrade(cfg, "head")  # 0007: the sources rebuild

    with dbmod.SessionLocal() as db:
        assert db.query(BackupRun).count() == 3  # history survived the rebuild
        # and FK enforcement is restored for the app's own connections
        assert db.execute(sa.text("PRAGMA foreign_keys")).scalar() == 1


def test_0005_preserves_effective_config_and_copies_only_non_defaults(clean_db):
    """Migrating to the org/group schema must not change any host's effective
    config, and defaults must be left to inherit (not frozen as overrides)."""
    import json

    from alembic import command

    from chronokeep.db import _alembic_config
    from chronokeep.models import Organization, Source

    _wipe()
    cfg = _alembic_config()
    command.upgrade(cfg, "2f96199c4ef7")  # 0004: pre-org schema, old columns present

    # A host that overrides some fields and leaves others at the default.
    with dbmod.engine.begin() as conn:
        conn.exec_driver_sql(
            "INSERT INTO sources (name, slug, enabled, ssh_host, ssh_port, ssh_user, "
            "auth_method, include_paths, exclude_patterns, one_file_system, dest_subdir, "
            "retention, schedule_cron, timeout_seconds, extra_rsync_args, created_at, "
            "updated_at) VALUES "
            "('h','h',1,'host.test',22,'backup','key','[\"/etc\",\"/root\"]','[]',0,'h',"
            "200,'0 2 * * *',21600,'[]','2026-01-01 00:00:00','2026-01-01 00:00:00')"
        )

    command.upgrade(cfg, "head")  # 0005

    with dbmod.SessionLocal() as db:
        src = db.query(Source).filter_by(slug="h").one()
        # effective config is unchanged
        assert src.retention == 200
        assert src.ssh_user == "backup"
        assert src.ssh_port == 22
        assert src.include_paths == ["/etc", "/root"]
        assert src.schedule_cron == "0 2 * * *"
        assert src.timeout_seconds == 21600
        # attached to the Default org
        org = db.query(Organization).filter_by(slug="default").one()
        assert src.organization_id == org.id
        # only NON-default values were frozen as overrides; defaults inherit
        overrides = src.settings_json
        assert overrides.get("retention") == 200
        assert overrides.get("ssh_user") == "backup"
        assert "ssh_port" not in overrides  # default 22 -> inherits
        assert "schedule_cron" not in overrides  # default cron -> inherits
        assert "timeout_seconds" not in overrides
        # include_paths is host-specific (differs from default []), so it's kept
        assert overrides.get("include_paths") == ["/etc", "/root"]
        json.dumps(overrides)  # serializable
