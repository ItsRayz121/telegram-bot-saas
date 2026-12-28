"""Scheduler bandwidth regression tests. No bot tokens or external services."""
from datetime import datetime, timedelta

import pytest
from flask import Flask
from sqlalchemy import event

from backend import models as m
from backend import scheduler_work as work

NOW = datetime(2026, 12, 28, 12)


@pytest.fixture
def store(monkeypatch):
    monkeypatch.delenv("SCHEDULER_WORK_CHECK", raising=False)
    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite://"
    m.db.init_app(app)
    with app.app_context():
        # Minimal data fixtures: unrelated message bodies, owners and tokens aren't needed.
        for model in (m.ScheduledMessage, m.Poll, m.OfficialScheduledMessage, m.OfficialPoll,
                      m.JoinRequest, m.Giveaway, m.GameRound, m.QuizConfig, m.QuizRound,
                      m.SocialAlert, m.EngagementCampaign, m.WorkspaceReminder, m.Meeting,
                      m.AutomationWorkflow):
            columns = ", ".join(f'"{c.name}" {c.type.compile(dialect=m.db.engine.dialect)}'
                                for c in model.__table__.columns)
            m.db.session.execute(m.db.text(f'CREATE TABLE "{model.__tablename__}" ({columns})'))
        statements = []
        event.listen(m.db.engine, "before_cursor_execute", lambda *args: statements.append(args[2]))
        yield statements


def insert(model, **values):
    # Bypass ORM defaults, just as if the row came from another worker.
    names = ", ".join(f'"{key}"' for key in values)
    binds = ", ".join(":" + key for key in values)
    m.db.session.execute(m.db.text(f'INSERT INTO "{model.__tablename__}" ({names}) VALUES ({binds})'),
                         values)
    m.db.session.commit()


def test_idle_tick_is_one_query_and_no_models(store):
    assert work.pending(NOW) == set()
    assert len(store) == 1
    assert not m.db.session.identity_map


@pytest.mark.parametrize("model,fields,job", [
    (m.ScheduledMessage, dict(send_at=NOW, is_sent=False), "messages"),
    (m.Poll, dict(scheduled_at=NOW, is_sent=False), "polls"),
    (m.OfficialScheduledMessage, dict(send_at=NOW, is_sent=False), "official_messages"),
    (m.OfficialPoll, dict(scheduled_at=NOW, is_sent=False), "official_polls"),
    (m.JoinRequest, dict(status="open", expires_at=NOW), "joins"),
    (m.Giveaway, dict(status="active", ends_at=NOW + timedelta(days=1)), "giveaways"),
    (m.Giveaway, dict(status="ended", announce_at=NOW), "giveaways"),
    (m.QuizRound, dict(status="live", ends_at=NOW + timedelta(days=1)), "quizzes"),
    (m.QuizRound, dict(status="scheduled", post_at=NOW), "quizzes"),
    (m.QuizConfig, dict(auto=True, next_at=NOW), "quizzes"),
    (m.GameRound, dict(status="live", ends_at=NOW), "games"),
    (m.SocialAlert, dict(active=True, next_check_at=NOW), "alerts"),
    (m.EngagementCampaign, dict(status="active", post_status="failed"), "campaigns"),
    (m.EngagementCampaign, dict(status="active", post_status="none"), "campaigns"),
    (m.WorkspaceReminder, dict(is_delivered=False, remind_at=NOW), "reminders"),
    (m.Meeting, dict(is_complete=False, reminder_sent=False, scheduled_at=NOW + timedelta(hours=1)), "meetings"),
    (m.AutomationWorkflow, dict(is_active=True), "automations"),
])
def test_work_appears_on_next_check_without_cache(store, model, fields, job):
    assert not work.pending(NOW)
    insert(model, **fields)
    assert work.pending(NOW) == {job}


def test_completed_and_future_work(store):
    insert(m.ScheduledMessage, send_at=NOW, is_sent=True)
    insert(m.Poll, scheduled_at=NOW + timedelta(days=2), is_sent=False)
    insert(m.QuizRound, status="ended")
    insert(m.GameRound, status="won", ends_at=NOW)
    insert(m.WorkspaceReminder, is_delivered=True, remind_at=NOW)
    assert not work.pending(NOW)
    assert work.pending(NOW + timedelta(days=2)) == {"polls"}


def test_disabled_or_failed_check_runs_original_jobs(store, monkeypatch):
    monkeypatch.setenv("SCHEDULER_WORK_CHECK", "0")
    assert work.pending(NOW) is None
    assert not store
    monkeypatch.delenv("SCHEDULER_WORK_CHECK")
    m.db.session.execute(m.db.text('DROP TABLE "' + m.Poll.__tablename__ + '"'))
    assert work.pending(NOW) is None
    assert m.db.session.execute(m.db.text("SELECT 1")).scalar() == 1


@pytest.mark.parametrize("flags,expired,expected", [
    (set(), False, set()),
    ({"polls", "alerts"}, False, {"_run_scheduled_polls", "_run_social_alerts"}),
    (None, False, None),
    (set(), True, None),
])
def test_one_tick_dispatch(monkeypatch, flags, expired, expected):
    import time
    from backend import app as app_mod

    class EndTick(BaseException):
        pass

    seen = set()
    clock = [0]

    def run(fn, *args, **kwargs):
        if fn is work.pending:
            clock[0] = 6 if expired else 0
            return flags
        seen.add(fn.__name__)

    def sleep(seconds):
        if seconds == 60:
            raise EndTick

    monkeypatch.setattr(time, "sleep", sleep)
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(app_mod, "_run_task_with_timeout", run)
    monkeypatch.setattr(app_mod, "_job_due", lambda *a: False)
    monkeypatch.setattr(app_mod, "_run_celery_jobs", lambda *a: None)
    with pytest.raises(EndTick):
        app_mod._scheduler_loop(app_mod.app)
    guarded = {"_run_scheduled_messages", "_run_scheduled_polls", "_run_official_scheduled_messages",
               "_run_official_scheduled_polls", "_run_join_requests", "_run_giveaways", "_run_quizzes",
               "_run_games", "_run_social_alerts", "_deliver_reminders", "_deliver_meeting_reminders",
               "_run_scheduled_automations", "_run_campaign_post_retry"}
    assert seen & guarded == (guarded if expected is None else expected)
    assert {"_run_night_mode", "run_digest_scheduler"} <= seen
