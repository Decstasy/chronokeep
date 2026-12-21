"""sources.name unique per organization, not globally

Multi-tenant orgs may each have a host called e.g. "web01". The global UNIQUE
on sources.name is replaced with a composite UNIQUE (organization_id, name).
slug and dest_subdir stay globally unique (URL/CLI id and on-disk path).

Revision ID: 9c3e4f5a6b72
Revises: 8b2d3e4f5a61
Create Date: 2026-12-21
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "9c3e4f5a6b72"
down_revision: str | None = "8b2d3e4f5a61"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Name the reflected unnamed column-level UNIQUE so batch mode can drop it.
_NAMING = {"uq": "uq_%(table_name)s_%(column_0_name)s"}


def upgrade() -> None:
    # A legacy pre-Alembic DB that was bridge-stamped may never have had the
    # column-level UNIQUE on name, so only drop it when it's actually there.
    uniques = sa.inspect(op.get_bind()).get_unique_constraints("sources")
    has_name_unique = any(uc["column_names"] == ["name"] for uc in uniques)
    with op.batch_alter_table("sources", naming_convention=_NAMING) as b:
        if has_name_unique:
            b.drop_constraint("uq_sources_name", type_="unique")
        b.create_unique_constraint("uq_sources_org_name", ["organization_id", "name"])


def downgrade() -> None:
    with op.batch_alter_table("sources", naming_convention=_NAMING) as b:
        b.drop_constraint("uq_sources_org_name", type_="unique")
        b.create_unique_constraint("uq_sources_name", ["name"])
