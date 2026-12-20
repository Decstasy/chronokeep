"""organizations, groups, memberships; move host settings into settings_json

Introduces the Org > Group > Host tree and scoped RBAC:
- new tables: organizations, groups, memberships
- sources gain organization_id (required), group_id (optional), settings_json
- the inheritable per-host columns move into settings_json, copying **only
  values that differ from the global default** so org/group inheritance can
  actually take effect, then those columns are dropped.

Revision ID: 7a1c2d3e4f50
Revises: 2f96199c4ef7
Create Date: 2026-12-20
"""
from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision: str = "7a1c2d3e4f50"
down_revision: str | None = "2f96199c4ef7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (column, kind, default) for the per-host settings that become overrides.
# A value is copied only when it differs from the default; defaults inherit.
_INHERIT = [
    ("ssh_port", "int", 22),
    ("ssh_user", "str", "root"),
    ("retention", "int", 7),
    ("schedule_cron", "str", "0 2 * * *"),
    ("include_paths", "list", []),
    ("exclude_patterns", "list", []),
    ("one_file_system", "bool", False),
    ("bandwidth_limit_kbps", "optint", None),
    ("timeout_seconds", "int", 6 * 3600),
    ("extra_rsync_args", "list", []),
    ("extra_ssh_options", "optstr", None),
    ("pre_hook", "optstr", None),
    ("post_hook", "optstr", None),
]


def _coerce(kind, raw):
    if raw is None:
        return None
    if kind == "int":
        return int(raw)
    if kind == "optint":
        n = int(raw)
        return n if n else None
    if kind == "bool":
        return bool(raw)
    if kind == "list":
        return json.loads(raw) if isinstance(raw, str) else list(raw)
    if kind == "optstr":
        s = str(raw).strip()
        return s or None
    return str(raw)


def _overrides(row_cols: dict) -> dict:
    """Keep only values that differ from the default, so defaults still inherit."""
    out: dict = {}
    for col, kind, default in _INHERIT:
        if col not in row_cols:
            continue  # column absent on a legacy DB — nothing to carry over
        val = _coerce(kind, row_cols[col])
        if kind == "list" and not val:
            val = []
        if val != default:
            out[col] = val
    return out


def upgrade() -> None:
    conn = op.get_bind()
    now = datetime.now(UTC)

    op.create_table(
        "organizations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(128), nullable=False, unique=True),
        sa.Column("slug", sa.String(128), nullable=False, unique=True),
        sa.Column("settings_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_organizations_slug", "organizations", ["slug"], unique=True)
    op.create_table(
        "groups",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "org_id",
            sa.Integer(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("slug", sa.String(128), nullable=False),
        sa.Column("settings_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_groups_org_id", "groups", ["org_id"])
    op.create_index("ix_groups_slug", "groups", ["slug"])
    op.create_table(
        "memberships",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "org_id",
            sa.Integer(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("role", sa.Enum("admin", "operator", "viewer", name="role"), nullable=False),
    )
    op.create_index("ix_memberships_user_id", "memberships", ["user_id"])
    op.create_index("ix_memberships_org_id", "memberships", ["org_id"])

    # Default org for every existing host.
    conn.execute(
        sa.text(
            "INSERT INTO organizations (name, slug, settings_json, created_at) "
            "VALUES ('Default', 'default', '{}', :now)"
        ),
        {"now": now},
    )
    org_id = conn.execute(
        sa.text("SELECT id FROM organizations WHERE slug = 'default'")
    ).scalar_one()

    op.add_column("sources", sa.Column("organization_id", sa.Integer(), nullable=True))
    op.add_column("sources", sa.Column("group_id", sa.Integer(), nullable=True))
    op.add_column("sources", sa.Column("settings_json", sa.JSON(), nullable=True))

    present = {r[1] for r in conn.execute(sa.text("PRAGMA table_info(sources)"))}
    inherit_cols = [c for c, _, _ in _INHERIT if c in present]
    select_cols = ", ".join(["id", *inherit_cols])
    for row in conn.execute(sa.text(f"SELECT {select_cols} FROM sources")).mappings():
        overrides = _overrides({c: row[c] for c in inherit_cols})
        conn.execute(
            sa.text("UPDATE sources SET organization_id = :o, settings_json = :s WHERE id = :id"),
            {"o": org_id, "s": json.dumps(overrides), "id": row["id"]},
        )

    with op.batch_alter_table("sources") as b:
        b.alter_column("organization_id", existing_type=sa.Integer(), nullable=False)
        b.alter_column("settings_json", existing_type=sa.JSON(), nullable=False)
        b.create_foreign_key(
            "fk_sources_org", "organizations", ["organization_id"], ["id"], ondelete="RESTRICT"
        )
        b.create_foreign_key(
            "fk_sources_group", "groups", ["group_id"], ["id"], ondelete="SET NULL"
        )
        for col in inherit_cols:
            b.drop_column(col)
    op.create_index("ix_sources_organization_id", "sources", ["organization_id"])
    op.create_index("ix_sources_group_id", "sources", ["group_id"])


def downgrade() -> None:
    # Re-add the moved columns (data not restored) and drop the new structure.
    with op.batch_alter_table("sources") as b:
        b.add_column(sa.Column("ssh_port", sa.Integer(), nullable=True))
        b.add_column(sa.Column("ssh_user", sa.String(128), nullable=True))
        b.add_column(sa.Column("retention", sa.Integer(), nullable=True))
        b.add_column(sa.Column("schedule_cron", sa.String(128), nullable=True))
        b.add_column(sa.Column("include_paths", sa.JSON(), nullable=True))
        b.add_column(sa.Column("exclude_patterns", sa.JSON(), nullable=True))
        b.add_column(sa.Column("one_file_system", sa.Boolean(), nullable=True))
        b.add_column(sa.Column("bandwidth_limit_kbps", sa.Integer(), nullable=True))
        b.add_column(sa.Column("timeout_seconds", sa.Integer(), nullable=True))
        b.add_column(sa.Column("extra_rsync_args", sa.JSON(), nullable=True))
        b.add_column(sa.Column("extra_ssh_options", sa.Text(), nullable=True))
        b.add_column(sa.Column("pre_hook", sa.Text(), nullable=True))
        b.add_column(sa.Column("post_hook", sa.Text(), nullable=True))
        b.drop_column("settings_json")
        b.drop_column("group_id")
        b.drop_column("organization_id")
    op.drop_table("memberships")
    op.drop_table("groups")
    op.drop_table("organizations")
