"""Alembic environment.

The database URL always comes from Chronokeep's settings (CHRONOKEEP_*), so the
same migrations run identically from the dev CLI and from the app at startup.
"""
from __future__ import annotations

from logging.config import fileConfig

from alembic import context

from chronokeep import models
from chronokeep.config import get_settings

config = context.config

if config.config_file_name is not None:
    try:
        fileConfig(config.config_file_name)
    except Exception:  # noqa: BLE001  (no logging config when run programmatically)
        pass

target_metadata = models.Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=get_settings().database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,  # SQLite needs batch mode for ALTER
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    from chronokeep.db import engine

    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
