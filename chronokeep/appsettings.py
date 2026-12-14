"""Runtime-editable global settings, stored in the key/value ``settings`` table.

These are admin-configurable from the web UI (unlike ``config.Settings``, which
is environment/deploy configuration).
"""
from __future__ import annotations

from .db import session_scope
from .models import Setting

DEFAULTS = {
    "ssh_options": "",  # global default extra ssh -o options
    "log_retention_runs": "0",  # run-log records to keep per source; 0 = match retention
}


def get(key: str) -> str:
    with session_scope() as db:
        row = db.get(Setting, key)
        return row.value if row is not None else DEFAULTS.get(key, "")


def set_value(key: str, value: str) -> None:
    with session_scope() as db:
        row = db.get(Setting, key)
        if row is None:
            db.add(Setting(key=key, value=value))
        else:
            row.value = value


def global_ssh_options() -> str:
    return get("ssh_options").strip()


def log_retention_runs() -> int:
    try:
        return max(0, int(get("log_retention_runs") or 0))
    except ValueError:
        return 0


def effective_ssh_options(source) -> str:
    """A source's own ssh options if set, else the global default."""
    own = (getattr(source, "extra_ssh_options", None) or "").strip()
    return own if own else global_ssh_options()


def log_keep_for(retention: int) -> int:
    """How many run records to keep for a source.

    Defaults to the snapshot retention, but a global override can only make it
    *longer* (never delete logs for runs whose snapshots still exist).
    """
    return max(max(1, retention), log_retention_runs())
