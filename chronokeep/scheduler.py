"""APScheduler integration — one cron job per enabled source."""

from __future__ import annotations

import logging

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from .db import session_scope
from .engine import runner
from .models import RunTrigger, Source

log = logging.getLogger("chronokeep.scheduler")
_scheduler: BackgroundScheduler | None = None


def _job_id(source_id: int) -> str:
    return f"source:{source_id}"


def _run_job(source_id: int) -> None:
    try:
        runner.run_backup(source_id, trigger=RunTrigger.scheduled)
    except Exception:  # noqa: BLE001
        log.exception("scheduled backup for source %s failed", source_id)


def get_scheduler() -> BackgroundScheduler:
    global _scheduler
    if _scheduler is None:
        # Schedules are interpreted in the server's local timezone, so a user's
        # "0 2 * * *" fires at 02:00 their time (and follows DST), not 02:00 UTC.
        from .schedule import local_tz

        _scheduler = BackgroundScheduler(timezone=local_tz())
    return _scheduler


def start() -> None:
    sched = get_scheduler()
    if not sched.running:
        sched.start()
    sync_jobs()


def shutdown() -> None:
    if _scheduler and _scheduler.running:
        _scheduler.shutdown(wait=False)


def upsert_job(source: Source) -> None:
    sched = get_scheduler()
    jid = _job_id(source.id)
    if not source.enabled:
        if sched.get_job(jid):
            sched.remove_job(jid)
        return
    from .schedule import local_tz

    try:
        trigger = CronTrigger.from_crontab(source.schedule_cron, timezone=local_tz())
    except (ValueError, TypeError):
        # Shouldn't happen — the form rejects invalid crons — but never let one
        # bad value take down sync_jobs for the whole fleet.
        log.error("invalid cron for source %s: %r", source.id, source.schedule_cron)
        return
    sched.add_job(
        _run_job,
        trigger=trigger,
        id=jid,
        args=[source.id],
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )


def remove_job(source_id: int) -> None:
    sched = get_scheduler()
    if sched.get_job(_job_id(source_id)):
        sched.remove_job(_job_id(source_id))


def sync_jobs() -> None:
    """Reconcile scheduler jobs with the current set of enabled sources."""
    with session_scope() as db:
        sources = db.query(Source).all()
        for s in sources:
            upsert_job(s)


def next_run_time(source_id: int):
    job = get_scheduler().get_job(_job_id(source_id))
    return job.next_run_time if job else None


def get_job(job_id: str):
    """Look up a job by its id (e.g. 'manual:3'); None if not scheduled."""
    return get_scheduler().get_job(job_id)


def run_now(source_id: int, trigger: RunTrigger = RunTrigger.manual) -> None:
    """Fire a one-off backup immediately on the scheduler's thread pool."""
    runner.mark_requested(source_id)  # immediate 'queued' feedback before the row exists
    get_scheduler().add_job(
        runner.run_backup,
        args=[source_id, trigger],
        id=f"manual:{source_id}",
        replace_existing=True,
        max_instances=1,
    )
