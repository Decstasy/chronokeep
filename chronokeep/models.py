"""Database models."""

from __future__ import annotations

import enum
from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


_MISSING = object()


def _inherited(key: str) -> property:
    """A Source property that reads the resolved value and writes a host override."""

    def getter(self):
        return self.effective[key]

    def setter(self, value):
        self.set_override(key, value)

    return property(getter, setter)


class AuthSource(str, enum.Enum):
    local = "local"
    ldap = "ldap"


class Role(str, enum.Enum):
    """A grant's capability within its scope (an org, or global if org is NULL)."""

    admin = "admin"  # full control: config, run, restore, manage within scope
    operator = "operator"  # run + restore; no config changes
    viewer = "viewer"  # read-only


# Severity order so a user with several grants gets the strongest.
_ROLE_RANK = {Role.viewer: 1, Role.operator: 2, Role.admin: 3}


def role_at_least(role: Role | None, need: Role) -> bool:
    """True when ``role`` grants at least the capability of ``need``."""
    return role is not None and _ROLE_RANK[role] >= _ROLE_RANK[need]


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(256), default="")
    # NULL for externally-authenticated (LDAP) users
    password_hash: Mapped[str | None] = mapped_column(String(256), nullable=True)
    auth_source: Mapped[AuthSource] = mapped_column(Enum(AuthSource), default=AuthSource.local)
    # Global super-administrator (you): full control over everything, incl. orgs,
    # users, and privileged settings. Org-scoped power comes from memberships.
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_login: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    memberships: Mapped[list[Membership]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )

    def role_for(self, org_id: int | None) -> Role | None:
        """Strongest role this user has over ``org_id`` (global grants apply too)."""
        if self.is_admin:
            return Role.admin
        best: Role | None = None
        for m in self.memberships:
            if m.org_id is None or m.org_id == org_id:
                if best is None or _ROLE_RANK[m.role] > _ROLE_RANK[best]:
                    best = m.role
        return best

    @property
    def role_label(self) -> str:
        """Short word for the top bar: the strongest role held anywhere."""
        if self.is_admin:
            return "administrator"
        ranks = sorted((m.role for m in self.memberships), key=lambda r: _ROLE_RANK[r])
        return ranks[-1].value if ranks else "member"

    @property
    def can_create_sources(self) -> bool:
        """Admin of at least one org — may add sources (to orgs they administer)."""
        return self.is_admin or any(m.role == Role.admin for m in self.memberships)


class Organization(Base):
    __tablename__ = "organizations"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True)
    slug: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    # Inheritable setting overrides for every host in this org (see settings_keys).
    settings_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    groups: Mapped[list[Group]] = relationship(
        back_populates="organization", cascade="all, delete-orphan"
    )


class Group(Base):
    __tablename__ = "groups"

    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    # Optional parent group, for nesting. Always within the same org. SET NULL on
    # delete promotes orphans to top-level; the service layer refuses to delete a
    # group that still has children or hosts, so that path is defensive only.
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("groups.id", ondelete="SET NULL", name="fk_groups_parent_id"),
        nullable=True,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(128))
    slug: Mapped[str] = mapped_column(String(128), index=True)
    settings_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    organization: Mapped[Organization] = relationship(back_populates="groups")
    parent: Mapped[Group | None] = relationship(
        "Group", remote_side=lambda: [Group.id], back_populates="children"
    )
    children: Mapped[list[Group]] = relationship("Group", back_populates="parent")

    def ancestor_chain(self) -> list[Group]:
        """This group's lineage, root first, ending with itself.

        Cycle- and depth-safe: a corrupt parent loop can't hang the walk.
        """
        chain: list[Group] = []
        seen: set[int] = set()
        node: Group | None = self
        while node is not None and len(chain) < 64:
            if node.id is not None and node.id in seen:
                break
            chain.append(node)
            if node.id is not None:
                seen.add(node.id)
            node = node.parent
        chain.reverse()
        return chain


class Membership(Base):
    """A user's role over one organization, or globally when ``org_id`` is NULL."""

    __tablename__ = "memberships"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    org_id: Mapped[int | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True, index=True
    )
    role: Mapped[Role] = mapped_column(Enum(Role), default=Role.viewer)

    user: Mapped[User] = relationship(back_populates="memberships")


class AuthMethod(str, enum.Enum):
    key = "key"  # Chronokeep-managed SSH key
    agent = "agent"  # forwarded ssh-agent
    password = "password"  # sshpass; discouraged, kept for legacy hosts


class Source(Base):
    """A backup source: one remote host + what/where/how-long to keep."""

    __tablename__ = "sources"
    # Name is unique within an organization (tenants may reuse host names); slug
    # and dest_subdir stay globally unique (URL/CLI id and on-disk path).
    __table_args__ = (UniqueConstraint("organization_id", "name", name="uq_sources_org_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    slug: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)

    # --- placement in the Org > Group > Host tree ---
    organization_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), index=True
    )
    group_id: Mapped[int | None] = mapped_column(
        ForeignKey("groups.id", ondelete="SET NULL"), nullable=True, index=True
    )
    organization: Mapped[Organization] = relationship()
    group: Mapped[Group | None] = relationship()

    # --- identity / transport (per-host, never inherited) ---
    ssh_host: Mapped[str] = mapped_column(String(256))
    auth_method: Mapped[AuthMethod] = mapped_column(Enum(AuthMethod), default=AuthMethod.key)
    # Fernet-encrypted secret: the dedicated SSH private key (key auth) or the
    # password (password auth). Never stored in the clear. Secrets stay per-host.
    secret_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    ssh_public_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    prev_secret_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    prev_ssh_public_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    secret_ref: Mapped[str | None] = mapped_column(String(512), nullable=True)

    # --- storage (per-host) ---
    dest_subdir: Mapped[str] = mapped_column(String(256))  # system-assigned; relative to storage_dir
    storage_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    # --- inheritable settings overrides (see settings_keys / settings_resolve) ---
    # Only the keys this host overrides; absent keys inherit group > org > global.
    # Read the *resolved* values via the same-named properties below.
    settings_json: Mapped[dict] = mapped_column(JSON, default=dict)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    runs: Mapped[list[BackupRun]] = relationship(
        back_populates="source",
        cascade="all, delete-orphan",
        order_by="BackupRun.started_at.desc()",
    )

    # --- resolved-settings shim: reads keep working under the old field names ---
    @property
    def effective(self) -> dict:
        eff = self.__dict__.get("_eff")
        if eff is None:
            from . import settings_resolve

            eff = settings_resolve.resolve_source(self)
            self.__dict__["_eff"] = eff
        return eff

    def clear_resolved(self) -> None:
        """Drop the memoized effective settings after changing any override."""
        self.__dict__.pop("_eff", None)

    def set_override(self, key: str, value) -> None:
        """Set one override on this host and invalidate the resolved cache."""
        d = dict(self.settings_json or {})
        d[key] = value
        self.settings_json = d
        self.clear_resolved()

    def clear_override(self, key: str) -> None:
        """Remove an override so the key inherits from group/org/global again."""
        d = dict(self.settings_json or {})
        if d.pop(key, _MISSING) is not _MISSING:
            self.settings_json = d
            self.clear_resolved()

    # Each inheritable field reads the resolved value and, when written, becomes
    # an explicit host override. Forms use set_override/clear_override for the
    # inherit-vs-override tri-state.
    ssh_port = _inherited("ssh_port")
    ssh_user = _inherited("ssh_user")
    retention = _inherited("retention")
    schedule_cron = _inherited("schedule_cron")
    include_paths = _inherited("include_paths")
    exclude_patterns = _inherited("exclude_patterns")
    one_file_system = _inherited("one_file_system")
    bandwidth_limit_kbps = _inherited("bandwidth_limit_kbps")
    timeout_seconds = _inherited("timeout_seconds")
    extra_rsync_args = _inherited("extra_rsync_args")
    extra_ssh_options = _inherited("extra_ssh_options")
    pre_hook = _inherited("pre_hook")
    post_hook = _inherited("post_hook")


class RunStatus(str, enum.Enum):
    running = "running"
    success = "success"
    failed = "failed"
    partial = "partial"  # rsync exit 23/24 — completed with some file-level errors
    aborted = "aborted"  # cancelled by an operator


class RunTrigger(str, enum.Enum):
    scheduled = "scheduled"
    manual = "manual"


class BackupRun(Base):
    __tablename__ = "backup_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    source: Mapped[Source] = relationship(back_populates="runs")

    trigger: Mapped[RunTrigger] = mapped_column(Enum(RunTrigger), default=RunTrigger.scheduled)
    status: Mapped[RunStatus] = mapped_column(
        Enum(RunStatus), default=RunStatus.running, index=True
    )
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    snapshot_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    link_dest_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    recycled_from: Mapped[str | None] = mapped_column(String(64), nullable=True)

    rsync_exit_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    bytes_transferred: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    num_files: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Extra rsync --stats fields (counts/bytes) that don't warrant their own column:
    # total_files, created_files, deleted_files, literal_bytes, matched_bytes,
    # bytes_sent, bytes_received, breakdown{reg,dir,link,…}. All integers.
    stats_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    log: Mapped[str] = mapped_column(Text, default="")

    @property
    def duration_seconds(self) -> float | None:
        if self.finished_at and self.started_at:
            return (self.finished_at - self.started_at).total_seconds()
        return None

    @property
    def stats(self) -> dict:
        """Extended stats as a dict (empty when absent)."""
        return self.stats_json or {}

    @property
    def network_bytes(self) -> int | None:
        """Actual bytes over the wire this run (sent + received)."""
        s = self.stats
        sent, recv = s.get("bytes_sent"), s.get("bytes_received")
        if sent is None or recv is None:
            return None
        return sent + recv

    @property
    def throughput_bps(self) -> float | None:
        """Derived transfer rate (bytes/sec) — not parsed, to stay locale-safe."""
        net, dur = self.network_bytes, self.duration_seconds
        if not net or not dur:
            return None
        return net / dur

    @property
    def unchanged_bytes(self) -> int | None:
        """Source data NOT transferred (already present / hard-linked)."""
        if self.total_bytes is None or self.bytes_transferred is None:
            return None
        return max(self.total_bytes - self.bytes_transferred, 0)


class Setting(Base):
    """Key/value app state (e.g. bootstrap-complete flag, active SSH key name)."""

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")
