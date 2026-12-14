"""Runner housekeeping."""

from __future__ import annotations

from datetime import UTC, datetime

from chronokeep.engine.runner import _parse_stats, reconcile_interrupted_runs
from chronokeep.models import AuthMethod, BackupRun, RunStatus, RunTrigger, Source


def test_parse_stats_plain_integers():
    stats = _parse_stats(
        "Number of regular files transferred: 44629\n"
        "Total file size: 1957557049 bytes\n"
        "Total transferred file size: 1957531712 bytes\n"
    )
    assert stats == {
        "num_files": 44629,
        "total_bytes": 1957557049,
        "xfer_bytes": 1957531712,
    }


def test_parse_stats_locale_grouped_numbers():
    # Real output from a German-locale rsync: '.' groups thousands, ',' is decimal.
    stats = _parse_stats(
        "Number of regular files transferred: 44.629\n"
        "Total file size: 1.957.557.049 bytes\n"
        "Total transferred file size: 1.957.531.712 bytes\n"
    )
    assert stats == {
        "num_files": 44629,
        "total_bytes": 1957557049,
        "xfer_bytes": 1957531712,
    }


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


def _mk_source(db):
    src = Source(
        name="y", slug="y", dest_subdir="y", ssh_host="h", ssh_port=22, ssh_user="u",
        auth_method=AuthMethod.agent, retention=3, schedule_cron="0 2 * * *",
        include_paths=["/etc"], exclude_patterns=[], one_file_system=False,
        timeout_seconds=3600, extra_rsync_args=[],
    )
    db.add(src)
    db.flush()
    return src


def test_abort_is_accepted_even_without_a_live_process():
    import pytest

    from chronokeep.engine import runner

    try:
        assert runner.abort_run(987654) is True
        assert 987654 in runner._aborted_runs
        with pytest.raises(runner._Aborted):
            runner._check_abort(987654)
    finally:
        runner._aborted_runs.discard(987654)


def test_prune_run_logs_keeps_most_recent(db_session):
    from datetime import timedelta

    from chronokeep.engine.runner import _prune_run_logs

    src = _mk_source(db_session)
    now = datetime.now(UTC)
    for i in range(6):
        db_session.add(BackupRun(
            source_id=src.id, trigger=RunTrigger.scheduled, status=RunStatus.success,
            started_at=now - timedelta(hours=i), snapshot_name=f"snap{i}",
        ))
    db_session.commit()

    _prune_run_logs(db_session, src.id, keep=3, live_snapshots=set())
    db_session.commit()

    kept = db_session.query(BackupRun).filter(BackupRun.source_id == src.id).all()
    assert len(kept) == 3
    # the three most recent survive
    assert {r.snapshot_name for r in kept} == {"snap0", "snap1", "snap2"}


def test_aborted_status_persists_through_migrated_schema(db_session):
    # No migration is needed for the new enum value: SQLAlchemy's Enum creates
    # no CHECK constraint by default. This proves it round-trips.
    src = _mk_source(db_session)
    run = BackupRun(
        source_id=src.id, trigger=RunTrigger.manual, status=RunStatus.aborted,
        started_at=datetime.now(UTC),
    )
    db_session.add(run)
    db_session.commit()
    db_session.expire_all()
    assert db_session.get(BackupRun, run.id).status == RunStatus.aborted


def test_prune_keeps_logs_for_live_snapshots(db_session):
    from datetime import timedelta

    from chronokeep.engine.runner import _prune_run_logs

    src = _mk_source(db_session)
    now = datetime.now(UTC)
    # Three OLD successful runs whose snapshots still exist on disk...
    for i in range(3):
        db_session.add(BackupRun(
            source_id=src.id, trigger=RunTrigger.scheduled, status=RunStatus.success,
            started_at=now - timedelta(hours=100 + i), snapshot_name=f"live{i}",
        ))
    # ...then three RECENT failures with no snapshot of their own.
    for i in range(3):
        db_session.add(BackupRun(
            source_id=src.id, trigger=RunTrigger.scheduled, status=RunStatus.failed,
            started_at=now - timedelta(hours=i), snapshot_name=None,
        ))
    db_session.commit()

    # keep=3 would, naively, keep only the three recent failures and prune the
    # successes — but their snapshots are live, so they must survive.
    _prune_run_logs(db_session, src.id, keep=3, live_snapshots={"live0", "live1", "live2"})
    db_session.commit()

    names = {r.snapshot_name for r in db_session.query(BackupRun).filter_by(source_id=src.id)}
    assert {"live0", "live1", "live2"} <= names
