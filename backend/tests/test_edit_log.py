"""Edited-message log (edit_log.py) on both bot types.

Run from the repo root:  python -m pytest backend/tests/test_edit_log.py
"""
import os
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-with-enough-length-1234")
os.environ.setdefault("ENCRYPTION_KEY", "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmE=")
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
from flask import Flask

from backend import edit_log, group_ref
from backend.models import db, AuditLog, Bot, BotEvent, Group, TelegramGroup, User
import backend.assistant.hub_models  # noqa: F401

CHAT, T0 = "-4001", datetime(2026, 12, 11, 10, 0)
ON = {"edit_log": {"enabled": True}}


@pytest.fixture(params=["official", "custom"])
def env(request, monkeypatch):
    monkeypatch.delenv("MESSAGE_LOG_ENABLED", raising=False)
    edit_log._texts.clear()
    edit_log._recent.clear()
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", TESTING=True, SECRET_KEY="x")
    db.init_app(app)
    with app.app_context():
        db.create_all()
        if request.param == "official":
            row, key = TelegramGroup(telegram_group_id=CHAT, title="G", bot_status="active", settings=dict(ON)), "official"
            db.session.add(row)
        else:
            u = User(email="a@b.c", password_hash="x", full_name="A")
            db.session.add(u)
            db.session.flush()
            bot = Bot(user_id=u.id, bot_token="t", bot_username="b", bot_name="B")
            db.session.add(bot)
            db.session.flush()
            row, key = Group(bot_id=bot.id, telegram_group_id=CHAT, group_name="G", settings=dict(ON)), f"bot:{bot.id}"
            db.session.add(row)
        db.session.commit()

        def msg(text, mid=1, after=120, **kw):
            user = NS(id=7, username="sam", first_name="Sam", is_bot=kw.pop("bot", False))
            return NS(chat_id=int(CHAT), message_id=mid, text=text, caption=None, from_user=user, location=None,
                      date=T0, edit_date=T0 + timedelta(seconds=after), **kw)

        def entries():
            db.session.expire_all()
            return [e["detail"] for e in edit_log.latest(group_ref.get(CHAT, key))]
        yield NS(app=app, key=key, msg=msg, entries=entries, row=row,
                 new=lambda m: edit_log.remember(ON, m), edit=lambda m: edit_log.record(app, key, m))


def test_before_and_after_are_recorded_and_the_next_edit_continues_from_there(env):
    env.new(env.msg("hello"))
    env.edit(env.msg("buy at scam.example"))
    env.edit(env.msg("hello again", after=300))
    assert sorted(env.entries()) == ["@sam: buy at scam.example → hello again", "@sam: hello → buy at scam.example"]


def test_unknown_before_says_so(env):
    env.edit(env.msg("new text"))
    assert env.entries() == ["@sam: (not known) → new text"]


def test_not_recorded(env, monkeypatch):
    env.new(env.msg("same"))
    env.edit(env.msg("same"))                      # nothing changed in the text
    env.edit(env.msg("typo fixed", mid=2, after=20))      # right after posting
    env.edit(env.msg("x", mid=3, bot=True))
    monkeypatch.setenv("MESSAGE_LOG_ENABLED", "0")
    env.edit(env.msg("x", mid=4))
    monkeypatch.delenv("MESSAGE_LOG_ENABLED")
    env.row.settings = {}
    db.session.commit()
    env.edit(env.msg("x", mid=5))
    assert env.entries() == []


def test_texts_are_kept_only_for_groups_that_switched_it_on(env):
    edit_log.remember({}, env.msg("private"))
    assert not edit_log._texts


def test_hourly_cap_and_old_entries_removed(env):
    env.edit(env.msg("old", mid=1))
    model, col = (BotEvent, "created_at") if env.key == "official" else (AuditLog, "timestamp")
    setattr(model.query.one(), col, datetime.utcnow() - timedelta(days=31))
    db.session.commit()
    for i in range(50):
        env.edit(env.msg(f"e{i}", mid=10 + i))
    assert model.query.count() == edit_log.PER_HOUR - 1     # the old one used a slot, then was removed


def test_other_activity_is_never_removed(env):
    ref = group_ref.get(CHAT, env.key)
    ref.log("ban", "kept", 1)
    db.session.commit()
    model, col = (BotEvent, "created_at") if env.key == "official" else (AuditLog, "timestamp")
    setattr(model.query.one(), col, datetime.utcnow() - timedelta(days=400))
    db.session.commit()
    env.edit(env.msg("x"))
    assert model.query.count() == 2
