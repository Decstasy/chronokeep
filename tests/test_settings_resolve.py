"""Inheritance resolution + the privileged-key registry."""

from __future__ import annotations

import pytest

from chronokeep.settings_keys import DEFAULTS, PRIVILEGED, validate_overrides
from chronokeep.settings_resolve import resolve


def test_defaults_when_nothing_overridden():
    r = resolve({})
    assert r["ssh_port"] == 22
    assert r["ssh_user"] == "root"
    assert r["retention"] == 7
    assert r["schedule_cron"] == "0 2 * * *"


def test_most_specific_wins():
    r = resolve(
        {"retention": 30},  # host
        group={"retention": 14, "ssh_user": "deploy"},
        org={"retention": 7, "ssh_user": "svc", "ssh_port": 2222},
        global_overrides={"ssh_port": 2200},
    )
    assert r["retention"] == 30  # host beats group/org
    assert r["ssh_user"] == "deploy"  # group beats org
    assert r["ssh_port"] == 2222  # org beats global


def test_org_applies_when_host_and_group_silent():
    r = resolve({}, group={}, org={"ssh_user": "backup"})
    assert r["ssh_user"] == "backup"


def test_nested_group_chain_layers_root_to_leaf():
    # groups=[root, ..., leaf]: a nested child's overrides beat its parent's,
    # and any group beats the org.
    r = resolve(
        {},
        org={"ssh_user": "svc", "retention": 7},
        groups=[
            {"retention": 30, "ssh_user": "team"},  # root group
            {"retention": 90},  # child group
        ],
    )
    assert r["retention"] == 90  # leaf group beats root group + org
    assert r["ssh_user"] == "team"  # root group beats org; leaf silent


def test_host_beats_the_whole_group_chain():
    r = resolve(
        {"retention": 5},
        org={"retention": 7},
        groups=[{"retention": 30}, {"retention": 90}],
    )
    assert r["retention"] == 5


def test_ancestor_chain_orders_root_first():
    from chronokeep.models import Group

    root = Group(id=1, name="root")
    mid = Group(id=2, name="mid")
    mid.parent = root
    leaf = Group(id=3, name="leaf")
    leaf.parent = mid
    assert [g.name for g in leaf.ancestor_chain()] == ["root", "mid", "leaf"]


def test_ancestor_chain_survives_a_corrupt_cycle():
    from chronokeep.models import Group

    a = Group(id=1, name="a")
    b = Group(id=2, name="b")
    a.parent = b
    b.parent = a  # corrupt parent loop must not hang the walk
    names = [g.name for g in a.ancestor_chain()]
    assert set(names) == {"a", "b"}
    assert len(names) == 2


def test_lists_replace_not_merge():
    r = resolve({"exclude_patterns": ["*.tmp"]}, org={"exclude_patterns": ["*.log", "*.bak"]})
    assert r["exclude_patterns"] == ["*.tmp"]


def test_unknown_keys_ignored_in_resolution():
    r = resolve({"bogus": 1})
    assert "bogus" not in r
    assert set(r) == set(DEFAULTS)


def test_validate_rejects_unknown_key():
    with pytest.raises(ValueError):
        validate_overrides({"nope": 1}, is_global_admin=True)


def test_validate_rejects_privileged_for_non_global():
    for name in PRIVILEGED:
        with pytest.raises(ValueError):
            validate_overrides({name: "x" if name != "extra_rsync_args" else []}, is_global_admin=False)


def test_validate_allows_privileged_for_global_admin():
    out = validate_overrides(
        {"pre_hook": "echo hi", "extra_rsync_args": ["--inplace"]}, is_global_admin=True
    )
    assert out["pre_hook"] == "echo hi"
    assert out["extra_rsync_args"] == ["--inplace"]


def test_validate_coerces_and_checks():
    out = validate_overrides({"ssh_port": "2222", "retention": "30"}, is_global_admin=False)
    assert out == {"ssh_port": 2222, "retention": 30}
    with pytest.raises(ValueError):
        validate_overrides({"ssh_port": 99999}, is_global_admin=False)
    with pytest.raises(ValueError):
        validate_overrides({"retention": 0}, is_global_admin=False)


def test_validate_rejects_bad_cron():
    with pytest.raises(ValueError):
        validate_overrides({"schedule_cron": "not a cron"}, is_global_admin=False)


def test_validate_rejects_unbalanced_ssh_options():
    with pytest.raises(ValueError):
        validate_overrides({"extra_ssh_options": "-o 'Foo"}, is_global_admin=True)


def test_bandwidth_zero_means_unlimited_none():
    out = validate_overrides({"bandwidth_limit_kbps": 0}, is_global_admin=False)
    assert out["bandwidth_limit_kbps"] is None


@pytest.mark.parametrize("bad", ["-oProxyCommand=sh", "-x", "ro ot", "a:b", "a/b"])
def test_validate_rejects_option_injection_ssh_user(bad):
    # ssh_user is inheritable (non-privileged), so an org/group admin could set it
    # via overrides; it must still be rejected before it can reach an rsync argv.
    with pytest.raises(ValueError):
        validate_overrides({"ssh_user": bad}, is_global_admin=True)


def test_validate_accepts_normal_ssh_user():
    assert validate_overrides({"ssh_user": " backup "}, is_global_admin=False)["ssh_user"] == "backup"


@pytest.mark.parametrize("login", ["alice@corp.local", "CORP\\alice", "svc-backup$"])
def test_validate_accepts_directory_ssh_user_override(login):
    # AD/SSSD logins must survive an org/group override save.
    assert validate_overrides({"ssh_user": login}, is_global_admin=False)["ssh_user"] == login
