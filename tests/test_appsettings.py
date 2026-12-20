"""Global settings: SSH-option resolution and log-retention policy."""

from __future__ import annotations

from types import SimpleNamespace

from chronokeep import appsettings


def test_source_options_override_global(clean_db):
    appsettings.set_value("ssh_options", "-o Compression=yes")
    src = SimpleNamespace(extra_ssh_options="-o ProxyJump=bastion")
    assert appsettings.effective_ssh_options(src) == "-o ProxyJump=bastion"


def test_global_is_the_default_when_source_has_none(db_session):
    # With no host/group/org override, a source inherits the global ssh options
    # (the global layer of the settings resolver).
    from chronokeep.models import Organization, Source

    appsettings.set_value("ssh_options", "-o Compression=yes")
    org = db_session.query(Organization).first()
    s = Source(name="g", slug="g", dest_subdir="g", ssh_host="h", organization_id=org.id)
    db_session.add(s)
    db_session.flush()
    assert s.extra_ssh_options == "-o Compression=yes"
    # An explicit host override wins over the global default.
    s.extra_ssh_options = "-o ProxyJump=bastion"
    assert s.extra_ssh_options == "-o ProxyJump=bastion"


def test_log_keep_for_is_never_below_retention(clean_db):
    appsettings.set_value("log_retention_runs", "0")
    assert appsettings.log_keep_for(14) == 14  # 0 => match retention
    appsettings.set_value("log_retention_runs", "100")
    assert appsettings.log_keep_for(14) == 100  # override extends
    appsettings.set_value("log_retention_runs", "5")
    assert appsettings.log_keep_for(14) == 14  # override can't shrink below retention
