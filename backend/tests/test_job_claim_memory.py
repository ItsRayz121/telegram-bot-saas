"""The scheduler asks the database about a job only when it can be due."""
import os
from datetime import datetime, timedelta

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-with-enough-length-1234")
os.environ.setdefault("ENCRYPTION_KEY", "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmE=")
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest  # noqa: E402

from backend import app as app_mod  # noqa: E402


@pytest.fixture
def ledger(monkeypatch):
    """Fake clock + in-memory scheduled_job_runs table."""
    state = {"now": datetime(2026, 12, 27, 0, 0), "rows": {}, "asked": 0}

    class Clock(datetime):
        @classmethod
        def utcnow(cls):
            return state["now"]

    def claim(_app, name, cutoff, now):
        state["asked"] += 1
        last = state["rows"].get(name)
        if last is not None and not last < cutoff:
            return False
        state["rows"][name] = now
        return True
    monkeypatch.setattr(app_mod, "datetime", Clock)
    monkeypatch.setattr(app_mod, "_claim_job", claim)
    monkeypatch.setattr(app_mod, "_job_next_ask", {})
    return state


def ticks(state, minutes, fn):
    ran = []
    for _ in range(minutes):
        if fn():
            ran.append(state["now"])
        state["now"] += timedelta(seconds=61)
    return ran


def test_interval_job_keeps_its_pace_with_few_questions(ledger):
    ran = ticks(ledger, 180, lambda: app_mod._job_due(None, "j", 1800))
    assert len(ran) == 6 and ledger["asked"] <= 8           # was 180 questions
    assert all(timedelta(minutes=30) <= b - a <= timedelta(minutes=32) for a, b in zip(ran, ran[1:]))


def test_every_minute_job_still_runs_every_tick(ledger):
    assert len(ticks(ledger, 20, lambda: app_mod._job_due(None, "m", 60))) == 20


def test_after_a_restart_a_job_is_at_most_a_little_late(ledger):
    ledger["rows"]["j"] = ledger["now"] - timedelta(minutes=20)      # another process ran it
    ran = ticks(ledger, 60, lambda: app_mod._job_due(None, "j", 1800))
    assert timedelta(minutes=10) < ran[0] - datetime(2026, 12, 27) <= timedelta(minutes=14)


def test_daily_job_runs_once_a_day_on_time(ledger):
    ran = ticks(ledger, 60 * 48, lambda: app_mod._job_due_daily(None, "d", 9))
    assert [(r.day, r.hour) for r in ran] == [(27, 9), (28, 9)]
    assert all(r.minute <= 2 for r in ran) and ledger["asked"] <= 4


def test_restart_does_not_repeat_a_daily_job(ledger):
    ledger["now"] = datetime(2026, 12, 27, 12, 0)
    ledger["rows"]["d"] = datetime(2026, 12, 27, 9, 0, 30)
    assert ticks(ledger, 300, lambda: app_mod._job_due_daily(None, "d", 9)) == []


def test_kill_switch_asks_every_time(ledger, monkeypatch):
    monkeypatch.setenv("JOB_CLAIM_MEMORY_ENABLED", "0")
    ticks(ledger, 10, lambda: app_mod._job_due(None, "j", 1800))
    assert ledger["asked"] == 10
