"""Runtime configuration, loaded from environment (prefix CHRONOKEEP_)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CHRONOKEEP_", env_file=".env", extra="ignore")

    # --- Core paths ---------------------------------------------------------
    data_dir: Path = Field(
        default=Path("/data"),
        description="Writable dir for the SQLite DB, SSH keys and known_hosts.",
    )
    storage_dir: Path = Field(
        default=Path("/backups"),
        description="Root dir where snapshot trees are written. Must support hardlinks.",
    )

    # --- Web / security -----------------------------------------------------
    secret_key: str = Field(
        default="change-me-in-production",
        description="Signing key for session cookies. Set a long random value.",
    )
    session_max_age: int = 60 * 60 * 12  # 12h
    cookie_secure: bool = False  # set True behind HTTPS

    # --- Secret encryption --------------------------------------------------
    # Dedicated key for encrypting secrets at rest (SSH private keys, passwords).
    # Falls back to secret_key if unset. Changing it makes already-stored
    # secrets unrecoverable — set a stable value and keep it safe.
    encryption_key: str | None = None

    # --- Auth backends ------------------------------------------------------
    # local | ldap  (local is always available for the bootstrap admin)
    auth_backends: str = "local"

    ldap_uri: str | None = None
    ldap_bind_dn: str | None = None
    ldap_bind_password: str | None = None  # may be a vault:// ref
    ldap_user_base: str | None = None
    ldap_user_filter: str = "(uid={username})"
    ldap_admin_group: str | None = None  # DN; members become admins

    # --- HashiCorp Vault ----------------------------------------------------
    vault_addr: str | None = None
    vault_token: str | None = None
    vault_kv_mount: str = "secret"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "chronokeep.db"

    @property
    def database_url(self) -> str:
        return f"sqlite:///{self.db_path}"

    @property
    def ssh_dir(self) -> Path:
        return self.data_dir / "ssh"

    @property
    def enabled_backends(self) -> list[str]:
        return [b.strip() for b in self.auth_backends.split(",") if b.strip()]

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self.ssh_dir.mkdir(parents=True, exist_ok=True, mode=0o700)


@lru_cache
def get_settings() -> Settings:
    return Settings()
