"""Chronokeep command-line interface."""

from __future__ import annotations

import typer

from .config import get_settings

app = typer.Typer(help="Chronokeep — hard-link SSH/rsync backups.", no_args_is_help=True)


def _reload_options() -> dict:
    """In --reload (dev) mode, watch ONLY the source package.

    Otherwise uvicorn watches the whole cwd — which under ``make run`` includes
    ``./backups``, so a running backup writing thousands of files would trip the
    reloader and restart the app mid-run (killing its own backup).
    """
    from pathlib import Path

    import chronokeep

    pkg_dir = str(Path(chronokeep.__file__).resolve().parent)
    return {"reload_dirs": [pkg_dir], "reload_excludes": ["*/backups/*", "*/data/*"]}


@app.command()
def serve(host: str = "0.0.0.0", port: int = 8080, reload: bool = False):
    """Run the web admin + scheduler."""
    import uvicorn

    extra = _reload_options() if reload else {}
    uvicorn.run("chronokeep.web.app:app", host=host, port=port, reload=reload, **extra)


@app.command()
def init():
    """Create data dirs and the database (idempotent)."""
    from .db import init_db

    get_settings().ensure_dirs()
    init_db()
    typer.echo("Initialized.")


@app.command()
def migrate():
    """Apply database migrations (upgrade to the latest schema)."""
    from .db import init_db

    get_settings().ensure_dirs()
    init_db()
    typer.echo("Schema up to date.")


@app.command()
def genkey():
    """Generate a throwaway ed25519 keypair and print it (for manual setups).

    Sources normally get their own key automatically when you add them; this is
    just a convenience for ad-hoc use.
    """
    from .engine import ssh

    private_pem, public_line = ssh.generate_keypair()
    typer.echo("# private key (OpenSSH):\n" + private_pem)
    typer.echo("# public key:\n" + public_line)
    typer.echo("\n# hardened authorized_keys line:\n" + ssh.authorized_keys_line(public_line))


@app.command("create-admin")
def create_admin(username: str, password: str):
    """Create a local admin user (for scripted bootstrap)."""
    from .auth.service import create_local_user
    from .db import init_db, session_scope

    get_settings().ensure_dirs()
    init_db()
    with session_scope() as db:
        create_local_user(db, username, password, is_admin=True)
    typer.echo(f"Admin '{username}' created.")


@app.command("reset-password")
def reset_password(
    username: str,
    password: str = typer.Option(
        None, "--password", "-p", help="New password. Omit to be prompted (keeps it out of shell history)."
    ),
    activate: bool = typer.Option(
        False, "--activate", help="Also re-enable the account if it was disabled."
    ),
    make_admin: bool = typer.Option(
        False, "--make-admin", help="Also grant this user admin."
    ),
):
    """Reset a local user's password (admin recovery, no UI needed).

    Matches the username case-insensitively so you can recover even if you
    forgot the exact capitalization. LDAP users are rejected — their password
    lives in the directory.
    """
    from sqlalchemy import func, select

    from .auth import security
    from .db import init_db, session_scope
    from .models import AuthSource, User

    get_settings().ensure_dirs()
    init_db()

    if password is None:
        password = typer.prompt("New password", hide_input=True, confirmation_prompt=True)
    if not password:
        typer.echo("Password must not be empty.", err=True)
        raise typer.Exit(1)

    with session_scope() as db:
        matches = (
            db.execute(select(User).where(func.lower(User.username) == username.lower()))
            .scalars()
            .all()
        )
        if not matches:
            typer.echo(f"No user named '{username}'.", err=True)
            raise typer.Exit(1)
        if len(matches) > 1:
            exact = [u for u in matches if u.username == username]
            if len(exact) != 1:
                names = ", ".join(sorted(u.username for u in matches))
                typer.echo(
                    f"Several users match '{username}' ({names}); re-run with the exact name.",
                    err=True,
                )
                raise typer.Exit(1)
            matches = exact
        user = matches[0]
        if user.auth_source != AuthSource.local:
            typer.echo(
                f"User '{user.username}' authenticates via {user.auth_source.value}; "
                "its password is managed by that backend.",
                err=True,
            )
            raise typer.Exit(1)
        was_inactive = not user.is_active
        user.password_hash = security.hash_password(password)
        if activate:
            user.is_active = True
        if make_admin:
            user.is_admin = True
        resolved = user.username

    typer.echo(f"Password reset for '{resolved}'. Log in with that exact username (case-sensitive).")
    if was_inactive and not activate:
        typer.echo("Note: this account is disabled — re-run with --activate to enable it.", err=True)


@app.command()
def backup(slug: str):
    """Run a backup for a source by slug, now, in the foreground."""
    from .db import init_db, session_scope
    from .engine.runner import run_backup
    from .models import RunTrigger, Source

    init_db()
    with session_scope() as db:
        src = db.query(Source).filter(Source.slug == slug).one_or_none()
        if src is None:
            typer.echo(f"No source with slug '{slug}'", err=True)
            raise typer.Exit(1)
        source_id = src.id
    run_id = run_backup(source_id, trigger=RunTrigger.manual)
    typer.echo(f"Run {run_id} finished.")


@app.command("list")
def list_sources():
    """List configured sources."""
    from .db import init_db, session_scope
    from .models import Source

    init_db()
    with session_scope() as db:
        for s in db.query(Source).order_by(Source.name).all():
            state = "on" if s.enabled else "off"
            typer.echo(
                f"{s.slug:20} {state:3} {s.ssh_user}@{s.ssh_host} keep={s.retention} cron='{s.schedule_cron}'"
            )


if __name__ == "__main__":
    app()
