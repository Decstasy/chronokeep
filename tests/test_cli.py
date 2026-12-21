"""CLI behaviour."""

from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from chronokeep.auth import security
from chronokeep.auth.service import authenticate, create_local_user
from chronokeep.cli import _reload_options, app
from chronokeep.config import get_settings
from chronokeep.models import AuthSource, User

runner = CliRunner()


def test_reload_watches_only_source_not_storage():
    """The dev reloader must not watch the backup storage dir.

    Otherwise a running backup (which writes thousands of files) trips WatchFiles
    and restarts the app mid-run — killing its own backup.
    """
    opts = _reload_options()
    watched = opts["reload_dirs"]
    assert len(watched) == 1

    pkg = Path(watched[0])
    assert pkg.name == "chronokeep"  # the source package, not the repo root
    assert "backups" not in str(pkg)

    # the storage dir must not sit inside the watched tree
    storage = get_settings().storage_dir.resolve()
    assert pkg not in storage.parents and pkg != storage
    assert "*/backups/*" in opts["reload_excludes"]


def test_reset_password_changes_hash_and_is_case_insensitive(db_session):
    create_local_user(db_session, "Decstasy", "oldpw", is_admin=True)
    db_session.commit()

    # Typing the wrong case still finds the account for recovery.
    result = runner.invoke(app, ["reset-password", "decstasy", "-p", "newpw"])
    assert result.exit_code == 0, result.output

    db_session.expire_all()
    assert authenticate(db_session, "Decstasy", "newpw") is not None
    assert authenticate(db_session, "Decstasy", "oldpw") is None


def test_reset_password_unknown_user_errors(db_session):
    result = runner.invoke(app, ["reset-password", "nobody", "-p", "x"])
    assert result.exit_code == 1
    assert "No user named" in result.output


def test_reset_password_rejects_empty(db_session):
    create_local_user(db_session, "u", "pw")
    db_session.commit()
    result = runner.invoke(app, ["reset-password", "u", "-p", ""])
    assert result.exit_code == 1
    assert "must not be empty" in result.output


def test_reset_password_refuses_ldap_user(db_session):
    db_session.add(User(username="dir", display_name="dir", auth_source=AuthSource.ldap))
    db_session.commit()
    result = runner.invoke(app, ["reset-password", "dir", "-p", "x"])
    assert result.exit_code == 1
    assert "directory" in result.output.lower() or "backend" in result.output.lower()


def test_reset_password_activate_reenables_account(db_session):
    user = create_local_user(db_session, "sleepy", "pw")
    user.is_active = False
    db_session.commit()

    result = runner.invoke(app, ["reset-password", "sleepy", "-p", "pw2", "--activate"])
    assert result.exit_code == 0, result.output

    db_session.expire_all()
    refreshed = db_session.get(User, user.id)
    assert refreshed.is_active is True
    assert security.verify_password(refreshed.password_hash, "pw2")


def test_reset_password_warns_when_account_disabled_and_not_activated(db_session):
    user = create_local_user(db_session, "dormant", "pw")
    user.is_active = False
    db_session.commit()

    result = runner.invoke(app, ["reset-password", "dormant", "-p", "pw2"])
    assert result.exit_code == 0, result.output
    assert "--activate" in result.output
