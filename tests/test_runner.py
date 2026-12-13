"""Runner housekeeping."""

from __future__ import annotations

from datetime import UTC, datetime

from chronokeep.engine.runner import reconcile_interrupted_runs
from chronokeep.models import AuthMethod, BackupRun, RunStatus, RunTrigger, Source


def test_reconcile_marks_orphaned_running_as_failed(db_session):
    src = Source(
        name="x", slug="x", dest_subdir="x", ssh_host="h", ssh_port=22, ssh_user="u",
        auth_method=AuthMethod.agent, retention=3, schedule_cron="0 2 * * *",
        include_paths=["/etc"], exclude_patterns=[], one_file_system=False,
        timeout_seconds=3600, extra_rsync_args=[],
    )
    db_session.add(src)
    db_session.flush()
    run = BackupRun(
        source_id=src.id, trigger=RunTrigger.manual, status=RunStatus.running,
        started_at=datetime.now(UTC),
    )
    db_session.add(run)
    db_session.commit()

    assert reconcile_interrupted_runs() == 1

    db_session.expire_all()
    updated = db_session.get(BackupRun, run.id)
    assert updated.status == RunStatus.failed
    assert updated.finished_at is not None
    assert "interrupted" in updated.log
