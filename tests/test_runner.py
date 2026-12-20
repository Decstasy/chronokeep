"""Runner housekeeping."""

from __future__ import annotations

from datetime import UTC, datetime

from chronokeep.engine.runner import _parse_stats, reconcile_interrupted_runs
from chronokeep.models import AuthMethod, BackupRun, Organization, RunStatus, RunTrigger, Source


def _org_id(db):
    return db.query(Organization).first().id

# Real --stats from a German-locale rsync ('.' groups thousands, ',' is decimal).
_DE_STATS = """\
Number of files: 50.707 (reg: 44.629, dir: 5.437, link: 641)
Number of created files: 50.707 (reg: 44.629, dir: 5.437, link: 641)
Number of deleted files: 0
Number of regular files transferred: 44.629
Total file size: 1.957.557.049 bytes
Total transferred file size: 1.957.531.712 bytes
Literal data: 1.957.531.712 bytes
Matched data: 0 bytes
File list size: 2.264.306
File list generation time: 0,001 seconds
Total bytes sent: 880.717
Total bytes received: 1.961.875.583

sent 880.717 bytes  received 1.961.875.583 bytes  42.209.812,90 bytes/sec
total size is 1.957.557.049  speedup is 1,00
"""

# Real --stats from an LC_ALL=C rsync 3.2.7 (','-grouped, deterministic).
_C_STATS = """\
Number of files: 1,501 (reg: 1,500, dir: 1)
Number of created files: 1,500 (reg: 1,500)
Number of deleted files: 0
Number of regular files transferred: 1,500
Total file size: 3,000,000 bytes
Total transferred file size: 3,000,000 bytes
Literal data: 3,000,000 bytes
Matched data: 0 bytes
Total bytes sent: 3,095,845
Total bytes received: 28,519
"""


def test_parse_stats_de_locale_full():
    s = _parse_stats(_DE_STATS)
    assert s["num_files"] == 44629
    assert s["total_bytes"] == 1957557049
    assert s["xfer_bytes"] == 1957531712
    assert s["total_files"] == 50707
    assert s["created_files"] == 50707
    assert s["deleted_files"] == 0
    assert s["literal_bytes"] == 1957531712
    assert s["matched_bytes"] == 0
    assert s["bytes_sent"] == 880717
    assert s["bytes_received"] == 1961875583
    assert s["breakdown"] == {"reg": 44629, "dir": 5437, "link": 641}


def test_parse_stats_c_locale_full():
    s = _parse_stats(_C_STATS)
    assert s["total_files"] == 1501
    assert s["num_files"] == 1500
    assert s["total_bytes"] == 3000000
    assert s["bytes_sent"] == 3095845
    assert s["bytes_received"] == 28519
    assert s["breakdown"] == {"reg": 1500, "dir": 1}


def test_parse_stats_does_not_confuse_prefixed_labels():
    # "Number of files" must not be captured by the "regular files transferred" rule.
    s = _parse_stats(_C_STATS)
    assert s["total_files"] != s["num_files"]


def test_parse_stats_never_raises_on_junk():
    assert _parse_stats("") == {}
    assert _parse_stats("garbage\x00\nTotal file size: not-a-number bytes") == {}
    # Truncated mid-number line still yields nothing bogus.
    assert _parse_stats("Total bytes received: ") == {}


def test_reconcile_marks_orphaned_running_as_failed(db_session):
    src = Source(
        name="x", slug="x", dest_subdir="x", ssh_host="h", ssh_port=22, ssh_user="u",
        organization_id=_org_id(db_session),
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
        organization_id=_org_id(db),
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


def test_parse_progress_line_mid_transfer():
    from chronokeep.engine.runner import _parse_progress_line

    p = _parse_progress_line("     40,000,000  52%  866.27MB/s    0:00:11 (xfr#1, ir-chk=1112/1114)")
    assert p == {
        "pct": 52, "bytes": 40000000, "rate": "866.27MB/s", "elapsed": "0:00:11",
        "files": 1, "chk_remaining": 1112, "chk_total": 1114,
    }


def test_parse_progress_line_first_tick_without_xfr_tail():
    from chronokeep.engine.runner import _parse_progress_line

    p = _parse_progress_line("         32,768   0%    0.00kB/s    0:00:00")
    assert p["pct"] == 0 and p["bytes"] == 32768 and p["files"] is None
    assert p["chk_remaining"] is None and p["chk_total"] is None


def test_parse_progress_line_accepts_to_chk_variant():
    from chronokeep.engine.runner import _parse_progress_line

    p = _parse_progress_line("  1,000,000  99%   10.00MB/s    0:01:40 (xfr#9, to-chk=3/900)")
    assert p["chk_remaining"] == 3 and p["chk_total"] == 900 and p["files"] == 9


def test_parse_progress_line_ignores_non_progress_output():
    from chronokeep.engine.runner import _parse_progress_line

    assert _parse_progress_line("Number of files: 1,234") is None
    assert _parse_progress_line("total size is 1,957,531,712  speedup is 382.1") is None
    assert _parse_progress_line("") is None
