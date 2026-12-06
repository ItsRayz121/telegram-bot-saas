"""'Your group has been quiet' DMs: capped per quiet spell, reset by activity.

Run from the repo root:  python -m pytest backend/tests/test_inactivity_nudge.py
Telegram and AI are faked.
"""
import os
from datetime import datetime, timedelta

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-with-enough-length-1234")
os.environ.setdefault("ENCRYPTION_KEY", "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmE=")
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
from flask import Flask

from backend import inactivity_nudge as nz
from backend.models import (db, User, TelegramGroup, BotDMMessage, OfficialMember,
                            Member, Group, MessageBuffer)

NOW = datetime(2026, 12, 6, 9, 30)
D = timedelta(days=1)


# ── decide(): the rules ──────────────────────────────────────────────────────

def test_active_group_gets_nothing():
    assert nz.decide(NOW, NOW - 3 * D, [], max_n=3, gap=7) is None


def test_quiet_group_gets_first_reminder():
    assert nz.decide(NOW, NOW - 8 * D, [], max_n=3, gap=7) == 1


def test_reminders_are_spaced_out():
    assert nz.decide(NOW, NOW - 10 * D, [NOW - 2 * D], max_n=3, gap=7) is None
    assert nz.decide(NOW, NOW - 20 * D, [NOW - 7 * D], max_n=3, gap=7) == 2


def test_stops_after_the_cap():
    sent = [NOW - 21 * D, NOW - 14 * D, NOW - 7 * D]
    assert nz.decide(NOW, NOW - 30 * D, sent, max_n=3, gap=7) is None
    assert nz.decide(NOW + 300 * D, NOW - 30 * D, sent, max_n=3, gap=7) is None


def test_new_activity_starts_a_fresh_spell():
    old_spell = [NOW - 60 * D, NOW - 53 * D, NOW - 46 * D]
    # Someone posted 10 days ago: the old reminders no longer count.
    assert nz.decide(NOW, NOW - 10 * D, old_spell, max_n=3, gap=7) == 1


def test_cap_is_configurable_but_never_above_five(monkeypatch):
    monkeypatch.setenv("INACTIVE_NUDGE_MAX", "50")
    assert nz.max_nudges() == 5
    monkeypatch.setenv("INACTIVE_NUDGE_MAX", "junk")
    assert nz.max_nudges() == 3


# ── compose(): text ──────────────────────────────────────────────────────────

class _TG:
    id = 1
    title = "Rook_chain *community*"


def test_template_strips_markdown_from_title_and_says_when_it_stops():
    text, src = nz.compose(None, _TG(), 9, 3, 3, use_ai=False)
    assert src == "template"
    assert "*Rookchain community*" in text
    assert "won't send more" in text


def test_ai_text_is_used_and_sanitised(monkeypatch):
    monkeypatch.setattr(nz, "_ai_body", lambda *a: "It's been quiet.\n• Run a *poll*\n• Ask_a question")
    text, src = nz.compose(object(), _TG(), 9, 1, 3)
    assert src == "ai"
    assert "Reminder 1 of 3" in text
    assert "*poll*" not in text and "Ask_a" not in text


def test_ai_failure_falls_back_to_template(monkeypatch):
    def boom(*a):
        raise RuntimeError("Platform AI isn't included in the Free plan.")
    monkeypatch.setattr(nz, "_ai_body", boom)
    text, src = nz.compose(object(), _TG(), 9, 2, 3)
    assert src == "template" and "Still quiet" in text


def test_kill_switch(monkeypatch):
    monkeypatch.setenv("INACTIVE_GROUP_NUDGES", "off")
    assert nz.run(lambda *a: pytest.fail("must not send")) == 0


# ── run(): end to end on a real (sqlite) database ────────────────────────────

@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("INACTIVE_NUDGE_AI", "off")
    a = Flask(__name__)
    a.config["SQLALCHEMY_DATABASE_URI"] = "sqlite://"
    a.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    db.init_app(a)
    with a.app_context():
        tables = [m.__table__ for m in (User, TelegramGroup, BotDMMessage, OfficialMember,
                                         Group, Member, MessageBuffer)]
        db.metadata.create_all(db.engine, tables=tables)
        yield a
        db.session.remove()


def _seed(last_activity):
    u = User(email="o@example.com", telegram_user_id="777")
    if hasattr(u, "set_password"):
        u.set_password("x" * 12)
    db.session.add(u)
    db.session.flush()
    tg = TelegramGroup(telegram_group_id="-100", title="Rookchain", owner_user_id=u.id,
                       bot_status="active", settings={}, last_activity=last_activity,
                       linked_at=NOW - 90 * D)
    db.session.add(tg)
    db.session.commit()
    return tg


def _run_daily(days):
    sent = []
    for d in range(days):
        nz.run(lambda uid, text: sent.append(text) or True, now=NOW + d * D)
    return sent


def test_daily_job_sends_three_then_stops(app):
    _seed(NOW - 8 * D)
    sent = _run_daily(60)
    assert len(sent) == 3
    assert "won't send more" in sent[-1]


def test_reminders_land_a_week_apart_even_if_the_run_starts_a_bit_early(app):
    _seed(NOW - 8 * D)
    days = []
    for d in range(30):
        # the daily run drifts by a few minutes; the gap must still be 7 days, not 8
        now = NOW + d * D - timedelta(minutes=5 if d % 2 else 0)
        nz.run(lambda *a: days.append(d) or True, now=now)
    assert days == [0, 7, 14]


def test_failed_send_is_not_counted(app):
    _seed(NOW - 8 * D)
    assert nz.run(lambda *a: False, now=NOW) == 0
    assert BotDMMessage.query.count() == 0


def test_activity_from_member_rows_counts(app):
    tg = _seed(None)
    db.session.add(OfficialMember(telegram_group_id=tg.telegram_group_id, telegram_user_id="5",
                                  last_message_at=NOW - 2 * D))
    db.session.commit()
    assert nz.group_last_activity(tg) == NOW - 2 * D
    assert _run_daily(1) == []


def test_old_untagged_reminders_count_toward_the_cap(app):
    tg = _seed(NOW - 30 * D)
    for k in (3, 2, 1):
        db.session.add(BotDMMessage(user_id=tg.owner_user_id, direction="out",
                                    intent="inactive_group_nudge",
                                    content=f"👋 Heads up: Your group *{tg.title}* hasn't had any messages",
                                    created_at=NOW - k * D))
    db.session.commit()
    assert _run_daily(30) == []
