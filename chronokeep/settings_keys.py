"""The registry of inheritable backup settings.

Each setting can be set at the global, organization, group, or host level and
resolves most-specific-wins (host > group > org > global default). A level
stores only the keys it overrides in its ``settings_json`` map; an absent key
means "inherit". Lists and option strings *replace* on override (consistent with
"more specific wins"), they do not merge.

``privileged`` keys are remote/local code-execution or cross-tenant vectors and
may be set **only by a global admin**, at any level — an org admin sees them
read-only. See ``validate_overrides``.
"""

from __future__ import annotations

import shlex
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class SettingKey:
    name: str
    kind: str  # "int" | "int?" | "str" | "str?" | "bool" | "list"
    default: object
    privileged: bool = False
    coerce: Callable[[object], object] | None = None


def _cron(v: object) -> str:
    # Validate with the SAME parser the scheduler uses (APScheduler's CronTrigger,
    # exactly 5 fields) so "accepted at any level" always means "schedulable".
    # croniter is more permissive (it accepts @daily, 6-field, …) and would let an
    # org/group value through that then silently fails to schedule every host.
    from .schedule import is_valid_cron

    s = str(v).strip()
    if not is_valid_cron(s):
        raise ValueError(f"invalid cron expression: {s!r}")
    return s


def _ssh_options(v: object) -> str:
    s = "" if v is None else str(v)
    shlex.split(s)  # raises ValueError on unbalanced quotes
    return s


def _ssh_user(v: object) -> str:
    # ssh_user is inheritable, so it can be set via org/group overrides too — not
    # only the source form. It lands in an rsync "user@host" spec and is handed to
    # ssh, so validate it here (the single coerce every level flows through) to
    # keep an option-injection value like "-oProxyCommand=…" out of the argv.
    from .engine.ssh import validate_ssh_user

    s = str(v).strip() or "root"
    return validate_ssh_user(s)


def _str_list(v: object) -> list[str]:
    if not isinstance(v, list):
        raise ValueError("expected a list")
    return [str(x) for x in v]


def _port(v: object) -> int:
    n = int(v)
    if not (1 <= n <= 65535):
        raise ValueError("port out of range")
    return n


def _pos_int(v: object) -> int:
    n = int(v)
    if n < 1:
        raise ValueError("must be >= 1")
    return n


def _opt_pos_int(v: object) -> int | None:
    if v in (None, "", 0, "0"):
        return None
    n = int(v)
    if n < 1:
        raise ValueError("must be >= 1")
    return n


def _opt_str(v: object) -> str | None:
    if v is None:
        return None
    s = str(v).strip()
    return s or None


KEYS: tuple[SettingKey, ...] = (
    SettingKey("ssh_port", "int", 22, coerce=_port),
    SettingKey("ssh_user", "str", "root", coerce=_ssh_user),
    SettingKey("retention", "int", 7, coerce=_pos_int),
    SettingKey("schedule_cron", "str", "0 2 * * *", coerce=_cron),
    SettingKey("include_paths", "list", [], coerce=_str_list),
    SettingKey("exclude_patterns", "list", [], coerce=_str_list),
    SettingKey("one_file_system", "bool", False, coerce=bool),
    SettingKey("bandwidth_limit_kbps", "int?", None, coerce=_opt_pos_int),
    SettingKey("timeout_seconds", "int", 6 * 3600, coerce=_pos_int),
    # --- privileged: local/remote code execution or transport control ---
    SettingKey("extra_rsync_args", "list", [], privileged=True, coerce=_str_list),
    SettingKey("extra_ssh_options", "str", "", privileged=True, coerce=_ssh_options),
    SettingKey("pre_hook", "str?", None, privileged=True, coerce=_opt_str),
    SettingKey("post_hook", "str?", None, privileged=True, coerce=_opt_str),
)

BY_NAME: dict[str, SettingKey] = {k.name: k for k in KEYS}
PRIVILEGED: frozenset[str] = frozenset(k.name for k in KEYS if k.privileged)
DEFAULTS: dict[str, object] = {k.name: k.default for k in KEYS}


def validate_overrides(overrides: dict, *, is_global_admin: bool) -> dict:
    """Validate/coerce an override map for one level. Returns a clean map.

    Rejects unknown keys and (for non-global admins) any privileged key. Each
    value is coerced/validated so one bad org-level value can't break every run
    under that org.
    """
    clean: dict = {}
    for name, value in overrides.items():
        key = BY_NAME.get(name)
        if key is None:
            raise ValueError(f"unknown setting: {name!r}")
        if key.privileged and not is_global_admin:
            raise ValueError(f"setting {name!r} may only be set by a global administrator")
        clean[name] = key.coerce(value) if key.coerce else value
    return clean
