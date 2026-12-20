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
    groups: list[dict] | None = None,
    global_overrides: dict | None = None,
) -> dict:
    """Merge raw override maps into one effective settings dict.

    ``groups`` is the ordered group chain, least specific first (root group down
    to the host's own group); a nested child's overrides win over its parent's.
    ``group`` is the single-group shorthand, kept for callers that don't nest.
    """
    chain: list[dict | None] = [global_overrides, org]
    if groups:
        chain.extend(groups)
    elif group:
        chain.append(group)
    chain.append(host)

    merged = dict(DEFAULTS)
    for layer in chain:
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
    org = None
    groups: list[dict] = []
    try:
        if getattr(source, "organization_id", None) and source.organization is not None:
            org = source.organization.settings_json
        if getattr(source, "group_id", None) and source.group is not None:
            groups = [g.settings_json or {} for g in source.group.ancestor_chain()]
    except Exception:  # noqa: BLE001 — detached/unloaded relationship: use host + defaults
        pass
    return resolve(
        getattr(source, "settings_json", None) or {},
        org=org,
        groups=groups,
        global_overrides=_global_layer(),
    )
