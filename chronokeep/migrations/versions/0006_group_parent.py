"""nested groups: groups.parent_id self-reference

Adds an optional parent group so groups can nest. SET NULL on delete promotes
orphans to top-level; the service layer refuses to delete a group that still has
children or hosts, so that path is only a backstop.

Revision ID: 8b2d3e4f5a61
Revises: 7a1c2d3e4f50
Create Date: 2026-12-20
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "8b2d3e4f5a61"
down_revision: str | None = "7a1c2d3e4f50"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("groups") as b:
        b.add_column(sa.Column("parent_id", sa.Integer(), nullable=True))
        b.create_foreign_key(
            "fk_groups_parent_id", "groups", ["parent_id"], ["id"], ondelete="SET NULL"
        )
    op.create_index("ix_groups_parent_id", "groups", ["parent_id"])


def downgrade() -> None:
    op.drop_index("ix_groups_parent_id", table_name="groups")
    with op.batch_alter_table("groups") as b:
        b.drop_constraint("fk_groups_parent_id", type_="foreignkey")
        b.drop_column("parent_id")
