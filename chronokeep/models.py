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
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class AuthSource(str, enum.Enum):
    local = "local"
    ldap = "ldap"


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(256), default="")
    # NULL for externally-authenticated (LDAP) users
    password_hash: Mapped[str | None] = mapped_column(String(256), nullable=True)
    auth_source: Mapped[AuthSource] = mapped_column(Enum(AuthSource), default=AuthSource.local)
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_login: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class AuthMethod(str, enum.Enum):
    key = "key"  # Chronokeep-managed SSH key
    agent = "agent"  # forwarded ssh-agent
    password = "password"  # sshpass; discouraged, kept for legacy hosts


class Source(Base):
    """A backup source: one remote host + what/where/how-long to keep."""

    __tablename__ = "sources"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True)
    slug: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)

    # --- transport ---
    ssh_host: Mapped[str] = mapped_column(String(256))
    ssh_port: Mapped[int] = mapped_column(Integer, default=22)
    ssh_user: Mapped[str] = mapped_column(String(128), default="root")
    auth_method: Mapped[AuthMethod] = mapped_column(Enum(AuthMethod), default=AuthMethod.key)
    # Fernet-encrypted secret: the dedicated SSH private key (key auth) or the
    # password (password auth). Never stored in the clear.
    secret_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    # This host's SSH public key — safe to display; what the operator installs.
    ssh_public_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    # One-level undo for key regeneration: the outgoing keypair is kept here so
    # a mis-clicked "regenerate" can be restored.
    prev_secret_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    prev_ssh_public_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Reserved for a future Vault reference (left for later).
    secret_ref: Mapped[str | None] = mapped_column(String(512), nullable=True)

    # --- what to back up ---
    include_paths: Mapped[list] = mapped_column(JSON, default=list)
    exclude_patterns: Mapped[list] = mapped_column(JSON, default=list)
    one_file_system: Mapped[bool] = mapped_column(Boolean, default=False)

    # --- where / retention / schedule ---
    dest_subdir: Mapped[str] = mapped_column(String(256))  # relative to storage_dir
    retention: Mapped[int] = mapped_column(Integer, default=7)  # snapshots to keep
    # On-disk bytes of this source's whole snapshot chain (hardlinks counted once),
    # cached at the end of each run — snapshots are immutable between runs, so it
    # stays exact until the next one. Avoids walking the tree per dashboard load.
    storage_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    schedule_cron: Mapped[str] = mapped_column(String(128), default="0 2 * * *")

    # --- advanced / tuning ---
    bandwidth_limit_kbps: Mapped[int | None] = mapped_column(Integer, nullable=True)
    timeout_seconds: Mapped[int] = mapped_column(Integer, default=6 * 3600)
    extra_rsync_args: Mapped[list] = mapped_column(JSON, default=list)
    # Extra ssh -o options for this source; blank falls back to the global default.
    extra_ssh_options: Mapped[str | None] = mapped_column(Text, nullable=True)
    pre_hook: Mapped[str | None] = mapped_column(Text, nullable=True)
    post_hook: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    runs: Mapped[list[BackupRun]] = relationship(
        back_populates="source",
        cascade="all, delete-orphan",
        order_by="BackupRun.started_at.desc()",
    )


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
