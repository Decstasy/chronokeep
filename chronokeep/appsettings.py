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

# In-process cache of the whole settings table. Single app instance per DB, so a
# simple cache cleared on write keeps the per-host settings resolver O(1) instead
# of one query per host on a 500-source dashboard.
_cache: dict[str, str] | None = None


def _load() -> dict[str, str]:
    global _cache
    if _cache is None:
        with session_scope() as db:
            _cache = {s.key: s.value for s in db.query(Setting).all()}
    return _cache


def get(key: str) -> str:
    val = _load().get(key)
    return val if val is not None else DEFAULTS.get(key, "")


def set_value(key: str, value: str) -> None:
    global _cache
    with session_scope() as db:
        row = db.get(Setting, key)
        if row is None:
            db.add(Setting(key=key, value=value))
        else:
            row.value = value
    _cache = None  # invalidate


def invalidate_cache() -> None:
    global _cache
    _cache = None


def global_ssh_options() -> str:
    return get("ssh_options").strip()


def log_retention_runs() -> int:
    try:
        return max(0, int(get("log_retention_runs") or 0))
    except ValueError:
        return 0


def effective_ssh_options(source) -> str:
    """Resolved ssh options for a source.

    ``source.extra_ssh_options`` already resolves host > group > org > global via
    the settings resolver (the global layer is the admin default from here), so
    this is now just that value.
    """
    return getattr(source, "extra_ssh_options", "") or ""


def log_keep_for(retention: int) -> int:
    """How many run records to keep for a source.

    Defaults to the snapshot retention, but a global override can only make it
    *longer* (never delete logs for runs whose snapshots still exist).
    """
    return max(max(1, retention), log_retention_runs())
