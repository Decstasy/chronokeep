"""Resolve a host's effective backup settings across the inheritance chain.

Precedence (most specific wins): host > group > organization > global. Each
layer contributes only the keys it overrides; unknown keys are ignored. Lists
and option strings replace, they do not merge.
"""

from __future__ import annotations

from .settings_keys import BY_NAME, DEFAULTS


def resolve(
    host: dict | None,
    *,
    org: dict | None = None,
    group: dict | None = None,
    global_overrides: dict | None = None,
) -> dict:
    """Merge raw override maps into one effective settings dict."""
    merged = dict(DEFAULTS)
    for layer in (global_overrides, org, group, host):
        if not layer:
            continue
        for name, value in layer.items():
            if name in BY_NAME:
                merged[name] = value
    return merged


def _global_layer() -> dict:
    from . import appsettings

    layer: dict = {}
    try:
        opts = appsettings.global_ssh_options()
    except Exception:  # noqa: BLE001 — no DB (sessionless unit test): no global layer
        return layer
    if opts:
        layer["extra_ssh_options"] = opts
    return layer


def resolve_source(source) -> dict:
    """Effective settings for a Source, walking its org/group relationships.

    Tolerant of a detached or not-yet-persisted Source (e.g. a unit test that
    builds one without a session): a relationship that can't be loaded simply
    falls back to the host overrides plus defaults.
    """
    org = group = None
    try:
        if getattr(source, "organization_id", None) and source.organization is not None:
            org = source.organization.settings_json
        if getattr(source, "group_id", None) and source.group is not None:
            group = source.group.settings_json
    except Exception:  # noqa: BLE001 — detached/unloaded relationship: use host + defaults
        pass
    return resolve(
        getattr(source, "settings_json", None) or {},
        org=org,
        group=group,
        global_overrides=_global_layer(),
    )
