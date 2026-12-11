"""Scheduled messages and polls of a custom bot that is off: 4 tries, one alert,
then stop. They used to be retried every minute forever.

Run from the repo root:  python -m pytest backend/tests/test_scheduled_retry_cap.py
"""
import asyncio
import os
import threading
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-with-enough-length-1234")
os.environ.setdefault("ENCRYPTION_KEY", "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmE=")
os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ["DISABLE_BACKGROUND_THREADS"] = "1"

import pytest
from flask import Flask

import backend.app as app_mod
from backend import retry_policy as rp
from backend.models import db, Bot, Group, Poll, ScheduledMessage, User
from backend.utils.schedule_edit import apply_edit
import backend.assistant.hub_models  # noqa: F401


class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, **kw):
        self.sent.append(kw)
        return NS(message_id=1)

    async def send_poll(self, **kw):
        self.sent.append(kw)


@pytest.fixture()
def env(monkeypatch):
    monkeypatch.delenv("RETRY_CAPS", raising=False)
    monkeypatch.delenv("RETRY_MAX_ATTEMPTS", raising=False)
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", TESTING=True, SECRET_KEY="x")
    db.init_app(app)
    alerts = []
    monkeypatch.setattr(rp, "notify_owner", lambda *a, **k: alerts.append((a, k)))
    clock = [datetime(2026, 12, 11, 9, 0)]

    class Clock(datetime):
        @classmethod
        def utcnow(cls):
            return clock[0]

    monkeypatch.setattr(app_mod, "datetime", Clock)
    monkeypatch.setattr(app_mod.bot_manager, "active_bots", {})
    with app.app_context():
        db.create_all()
        u = User(email="o@example.com", password_hash="x", full_name="Owner")
        db.session.add(u)
        db.session.flush()
        b = Bot(user_id=u.id, bot_token="t", bot_username="b", is_active=False)
        db.session.add(b)
        db.session.flush()
        g = Group(bot_id=b.id, telegram_group_id="-1001", group_name="G")
        db.session.add(g)
        db.session.commit()
        yield NS(user=u, bot=b, group=g, alerts=alerts, clock=clock)
        db.session.remove()


def _message(env, **kw):
    m = ScheduledMessage(group_id=env.group.id, title="Rules", message_text="hi",
                         send_at=env.clock[0], is_sent=False, **kw)
    db.session.add(m)
    db.session.commit()
    return m


def _poll(env):
    p = Poll(group_id=env.group.id, question="Q?", options=["a", "b"],
             scheduled_at=env.clock[0], is_sent=False)
    db.session.add(p)
    db.session.commit()
    return p


def _minutes(env, job, n):
    for _ in range(n):
        job()
        env.clock[0] += timedelta(minutes=1)


def _bot_on(env, monkeypatch):
    fake = FakeBot()
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    env.bot.is_active = True
    db.session.commit()
    monkeypatch.setattr(app_mod.bot_manager, "active_bots",
                        {env.bot.id: NS(application=NS(bot=fake), loop=loop)})
    return fake, loop


def _drain(loop):
    async def _noop():
        pass
    asyncio.run_coroutine_threadsafe(_noop(), loop).result(5)


@pytest.mark.parametrize("make,job", [
    (_message, app_mod._run_scheduled_messages),
    (_poll, app_mod._run_scheduled_polls),
])
def test_stops_after_four_tries_and_alerts_once(env, make, job):
    row = make(env)
    _minutes(env, job, 120)
    db.session.refresh(row)
    assert row.send_attempts == 4
    assert row.is_sent is False          # never claimed as sent
    assert row.to_dict()["not_sent"] is True
    assert len(env.alerts) == 1
    args, kw = env.alerts[0]
    assert args[0] == env.user.id
    assert kw["url"].startswith(f"/bot/{env.bot.id}/group/{env.group.id}?tab=")


def test_bot_back_before_the_cap_still_sends(env, monkeypatch):
    m = _message(env)
    _minutes(env, app_mod._run_scheduled_messages, 2)
    fake, loop = _bot_on(env, monkeypatch)
    _minutes(env, app_mod._run_scheduled_messages, 6)
    _drain(loop)
    db.session.refresh(m)
    assert m.is_sent and len(fake.sent) == 1 and not env.alerts


def test_given_up_one_off_is_not_sent_late(env, monkeypatch):
    m = _message(env)
    _minutes(env, app_mod._run_scheduled_messages, 60)
    fake, loop = _bot_on(env, monkeypatch)
    _minutes(env, app_mod._run_scheduled_messages, 3)
    _drain(loop)
    db.session.refresh(m)
    assert not fake.sent and not m.is_sent


def test_repeating_series_resumes_at_its_next_slot(env, monkeypatch):
    start = env.clock[0]
    m = _message(env, repeat_interval=1440)
    _minutes(env, app_mod._run_scheduled_messages, 60)
    assert len(env.alerts) == 1
    env.clock[0] = start + timedelta(days=3, hours=2)
    _minutes(env, app_mod._run_scheduled_messages, 5)   # bot still off: silent
    assert len(env.alerts) == 1
    fake, loop = _bot_on(env, monkeypatch)
    app_mod._run_scheduled_messages()
    _drain(loop)
    db.session.refresh(m)
    assert not fake.sent                                 # no stale post on return
    assert m.send_at == start + timedelta(days=4) and m.send_attempts == 0
    env.clock[0] = m.send_at
    app_mod._run_scheduled_messages()
    _drain(loop)
    assert len(fake.sent) == 1


def test_repeating_message_forgets_failed_tries_after_a_send(env, monkeypatch):
    m = _message(env, repeat_interval=60)
    _minutes(env, app_mod._run_scheduled_messages, 2)
    assert m.send_attempts == 2
    fake, loop = _bot_on(env, monkeypatch)
    _minutes(env, app_mod._run_scheduled_messages, 6)
    _drain(loop)
    db.session.refresh(m)
    assert len(fake.sent) == 1 and m.send_attempts == 0


def test_resume_respects_the_stop_date(env, monkeypatch):
    start = env.clock[0]
    m = _message(env, repeat_interval=1440, stop_date=start + timedelta(days=2))
    _minutes(env, app_mod._run_scheduled_messages, 60)
    env.clock[0] = start + timedelta(days=5)
    fake, _ = _bot_on(env, monkeypatch)
    app_mod._run_scheduled_messages()
    db.session.refresh(m)
    assert m.is_sent and not fake.sent


def test_new_time_gives_a_fresh_set_of_tries(env):
    m = _message(env)
    _minutes(env, app_mod._run_scheduled_messages, 60)
    apply_edit(m, {"title": "Only the title"}, now=env.clock[0])
    assert m.send_attempts == 4
    apply_edit(m, {"send_at": "2026-12-12T09:00"}, now=env.clock[0])
    assert m.send_attempts == 0 and m.last_attempt_at is None
    assert m.to_dict()["not_sent"] is False


def test_kill_switch_restores_unlimited_retries(env, monkeypatch):
    monkeypatch.setenv("RETRY_CAPS", "off")
    m = _message(env)
    _minutes(env, app_mod._run_scheduled_messages, 60)
    assert not env.alerts and not m.send_attempts
    fake, loop = _bot_on(env, monkeypatch)
    app_mod._run_scheduled_messages()
    _drain(loop)
    assert len(fake.sent) == 1
