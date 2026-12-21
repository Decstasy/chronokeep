"""Pure schedule math + derived health, with an injected clock."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from chronokeep.models import RunStatus
from chronokeep.schedule import Health, health_of, is_valid_cron, next_fire, prev_fire

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)  # 13:00 CET


@pytest.fixture(autouse=True)
def _pin_local_tz(monkeypatch):
    """Pin the "local" timezone so the time assertions hold on any CI host
    (tzlocal would otherwise return UTC on a UTC runner). Both `_fire` and the
    `localtime` filter look up `local_tz` at call time, so one patch covers all."""
    from zoneinfo import ZoneInfo

    monkeypatch.setattr("chronokeep.schedule.local_tz", lambda: ZoneInfo("Europe/Berlin"))


def _src(*, enabled=True, cron="0 2 * * *", created=datetime(2026, 1, 1)):
    return SimpleNamespace(enabled=enabled, schedule_cron=cron, created_at=created)


def _run(status, started):
    return SimpleNamespace(status=status, started_at=started)


# --- cron validation ---------------------------------------------------------

@pytest.mark.parametrize(
    "expr,ok",
    [
        ("0 2 * * *", True),
        ("40 1 * * *", True),
        ("*/15 * * * *", True),
        ("1 40 * * *", False),  # hour 40 — the real-world bad value
        ("bogus", False),
        ("", False),
    ],
)
def test_is_valid_cron(expr, ok):
    assert is_valid_cron(expr) is ok


def test_fire_helpers_are_local_time_and_utc_aware():
    # 0 2 * * * is 02:00 local (01:00 UTC in winter CET).
    p = prev_fire("0 2 * * *", NOW)
    n = next_fire("0 2 * * *", NOW)
    assert p == datetime(2026, 12, 21, 1, 0, tzinfo=UTC)
    assert n == datetime(2026, 12, 22, 1, 0, tzinfo=UTC)


def test_fire_helpers_none_for_invalid_cron():
    assert prev_fire("1 40 * * *", NOW) is None
    assert next_fire("1 40 * * *", NOW) is None


# --- derived health ----------------------------------------------------------

def test_disabled():
    assert health_of(_src(enabled=False), None, NOW)[0] is Health.disabled


def test_running_wins():
    run = _run(RunStatus.running, NOW - timedelta(minutes=5))
    assert health_of(_src(), run, NOW)[0] is Health.running


def test_failed_and_aborted_are_distinct():
    fired = NOW - timedelta(minutes=5)
    assert health_of(_src(), _run(RunStatus.failed, fired), NOW)[0] is Health.failed
    assert health_of(_src(), _run(RunStatus.aborted, fired), NOW)[0] is Health.aborted


def test_fresh_success_is_healthy():
    # last fire was 01:00 UTC today; a run after that is current.
    run = _run(RunStatus.success, datetime(2026, 12, 21, 1, 30, tzinfo=UTC))
    assert health_of(_src(), run, NOW)[0] is Health.healthy


def test_partial_counts_as_a_backup_but_is_labelled():
    run = _run(RunStatus.partial, datetime(2026, 12, 21, 1, 30, tzinfo=UTC))
    state, label = health_of(_src(), run, NOW)
    assert state is Health.healthy and label == "partial"


def test_stale_success_is_overdue():
    # succeeded yesterday, today's fire (01:00 UTC) came and went with no run.
    run = _run(RunStatus.success, datetime(2026, 12, 20, 1, 30, tzinfo=UTC))
    assert health_of(_src(), run, NOW)[0] is Health.overdue


def test_never_run_past_due_is_overdue_not_idle():
    # created long ago, a fire has passed, nothing ran -> overdue (the bug report).
    assert health_of(_src(created=datetime(2026, 1, 1)), None, NOW)[0] is Health.overdue


def test_never_run_but_created_after_last_fire_is_pending():
    # created at 11:00 UTC today; last fire was 01:00 UTC -> not due yet.
    src = _src(created=datetime(2026, 12, 21, 11, 0))
    assert health_of(src, None, NOW)[0] is Health.pending


def test_invalid_cron_is_flagged_even_with_a_recent_success():
    # source 1's real situation: a manual success but a cron that can never fire.
    # It must not read "healthy" — the broken schedule has to surface.
    run = _run(RunStatus.success, datetime(2026, 12, 21, 1, 30, tzinfo=UTC))
    state, label = health_of(_src(cron="1 40 * * *"), run, NOW)
    assert state is Health.overdue and label == "invalid schedule"


def test_invalid_cron_never_run_is_flagged_overdue():
    assert health_of(_src(cron="1 40 * * *"), None, NOW)[0] is Health.overdue


def test_naive_started_at_is_treated_as_utc():
    # runs are stored UTC-naive; a naive fresh run must read as healthy, not overdue.
    run = _run(RunStatus.success, datetime(2026, 12, 21, 1, 30))  # naive == UTC
    assert health_of(_src(), run, NOW)[0] is Health.healthy
