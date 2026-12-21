"""Schedule math and derived source health — pure, timezone-correct, testable.

Two concepts the rest of the app builds on:

* **Cron schedules are evaluated in the server's local timezone.** A user who
  writes ``0 2 * * *`` means 02:00 *their* time; the scheduler and these helpers
  agree on that. Run timestamps are stored UTC-naive (``utcnow``), so the fire
  helpers return aware-UTC datetimes that compare cleanly against them.

* **A source's *health* is derived, with one meaning per state** — distinct from
  a run's factual *status*. ``health_of`` is a pure function of (source, its most
  recent run, now); inject ``now`` to test it.
"""

from __future__ import annotations

import enum
from datetime import UTC, datetime

from .models import RunStatus


class Health(str, enum.Enum):
    """Derived fleet-triage state for a source. One clear meaning each."""

    running = "running"    # a run is in progress
    healthy = "healthy"    # has a current backup (success/partial) within schedule
    overdue = "overdue"    # due has passed with no good backup since (missed / stale / never-run)
    failed = "failed"      # the most recent run failed
    aborted = "aborted"    # the most recent run was cancelled by an operator
    pending = "pending"    # enabled & scheduled, no backup yet, first fire not yet due
    disabled = "disabled"  # turned off — not scheduled to run


def local_tz():
    """The server's local timezone (schedules are interpreted here)."""
    from tzlocal import get_localzone

    return get_localzone()


def _as_utc(dt: datetime) -> datetime:
    """Treat a naive datetime as UTC (that's how runs are stored); pass aware through."""
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def is_valid_cron(expr: object) -> bool:
    """True if `expr` is a 5-field cron the scheduler can actually run.

    Validated with APScheduler's own parser so "accepted by the form" always
    means "schedulable" — no silently-unscheduled sources.
    """
    from apscheduler.triggers.cron import CronTrigger

    try:
        CronTrigger.from_crontab(str(expr).strip(), timezone=local_tz())
        return True
    except (ValueError, TypeError):
        return False


def _fire(cron: str, now: datetime, which: str) -> datetime | None:
    from croniter import croniter

    local = _as_utc(now).astimezone(local_tz())
    try:
        it = croniter(str(cron).strip(), local)
        got = it.get_prev(datetime) if which == "prev" else it.get_next(datetime)
    except (ValueError, KeyError, AttributeError):
        return None
    return got.astimezone(UTC)


def prev_fire(cron: str, now: datetime) -> datetime | None:
    """Most recent scheduled fire at/before `now`, as aware UTC. None if cron is invalid."""
    return _fire(cron, now, "prev")


def next_fire(cron: str, now: datetime) -> datetime | None:
    """Next scheduled fire after `now`, as aware UTC. None if cron is invalid."""
    return _fire(cron, now, "next")


def upcoming(cron: str, now: datetime, count: int = 3) -> list[datetime]:
    """The next `count` fires after `now`, as aware UTC. Empty if cron is invalid."""
    from croniter import croniter

    if not is_valid_cron(cron):
        return []
    local = _as_utc(now).astimezone(local_tz())
    try:
        it = croniter(str(cron).strip(), local)
        return [it.get_next(datetime).astimezone(UTC) for _ in range(count)]
    except (ValueError, KeyError, AttributeError):
        return []


def health_of(source, last, now: datetime) -> tuple[Health, str]:
    """Derive (state, label) for a source from its most recent run and the clock.

    Precedence is last-run-centric so the headline reflects the latest attempt,
    with freshness deciding whether a *good* last run is still current:
    disabled → running → failed → aborted → (good but stale) overdue → healthy;
    a never-run source is overdue once a fire has passed since it was created,
    else pending (waiting for its first fire).
    """
    if not source.enabled:
        return Health.disabled, "disabled"

    if last is not None:
        if last.status == RunStatus.running:
            return Health.running, "running"
        if last.status == RunStatus.failed:
            return Health.failed, "failed"
        if last.status == RunStatus.aborted:
            return Health.aborted, "aborted"

    # Resolve the schedule once. An unschedulable cron can never fire, so flag it
    # even when a manual run succeeded — otherwise a broken schedule hides behind
    # that run and silently never backs up (the reported failure mode).
    pf = prev_fire(source.schedule_cron, now)
    if pf is None:
        return Health.overdue, "invalid schedule"

    if last is not None:  # success / partial — a backup exists; is it still current?
        if _as_utc(last.started_at) < pf:
            return Health.overdue, "overdue"
        return Health.healthy, "partial" if last.status == RunStatus.partial else "healthy"

    # never run
    if _as_utc(source.created_at) > pf:
        return Health.pending, "scheduled"  # created after the last fire: not due yet
    return Health.overdue, "overdue"
