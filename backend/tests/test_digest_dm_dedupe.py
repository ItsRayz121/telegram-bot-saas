"""Digest reports must DM each person once, even when the board owner is
also ticked in the "selected admins" list (the owner is always a group admin).

Run from the repo root:  python -m pytest backend/tests/test_digest_dm_dedupe.py
Telegram is faked everywhere.
"""
import asyncio
import os
from types import SimpleNamespace as NS

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-with-enough-length-1234")
os.environ.setdefault("ENCRYPTION_KEY", "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmE=")
os.environ.setdefault("DATABASE_URL", "sqlite://")

import telegram

from backend.routes import digest as dg


OWNER_TG = "111"


def _recipients(**over):
    rec = {"send_to_group": False, "owner_dm": True, "selected_admin_ids": [OWNER_TG, "222"]}
    rec.update(over)
    return {"digest": {"recipients": rec}}


class _FakeBot:
    sent = []

    def __init__(self, token=None):
        pass

    async def send_message(self, chat_id, **_):
        _FakeBot.sent.append(str(chat_id))


# ── helper ────────────────────────────────────────────────────────────────────

def test_admin_ids_drop_the_owner_and_repeats():
    assert dg.admin_dm_ids([OWNER_TG, "222", 222, " 333 ", ""], exclude=111) == ["222", "333"]
    assert dg.admin_dm_ids(None) == []
    assert dg.admin_dm_ids(["5", "5"], exclude=None) == ["5"]


# ── official board: "Send report now" ───────────────────────────────────────

def test_official_send_now_dms_owner_once(monkeypatch):
    from backend.routes import official_settings as os_
    _FakeBot.sent = []
    monkeypatch.setattr(telegram, "Bot", _FakeBot)
    monkeypatch.setattr(dg, "_build_report_data_for_official", lambda *_: {})
    monkeypatch.setattr(dg, "_format_report_message", lambda *_: "report")
    monkeypatch.setattr(os_.TelegramBotStarted, "has_started", staticmethod(lambda _id: True))

    tg = NS(id=1, telegram_group_id="-100", title="G", settings=_recipients())
    owner = NS(id=9, telegram_user_id=int(OWNER_TG))
    assert os_._do_send_official_report(tg, "tok", owner, "Weekly Report", None) is True
    assert sorted(_FakeBot.sent) == [OWNER_TG, "222"]


# ── custom bot: "Send report now" and the scheduler share _do_send_report ────

def test_custom_bot_report_dms_owner_once(monkeypatch):
    from backend import models
    sent = []

    async def fake_send(_token, chat_id, _text, _thread=None):
        sent.append(str(chat_id))

    owner = NS(id=9, telegram_user_id=OWNER_TG)
    monkeypatch.setattr(dg, "_send_telegram_message", fake_send)
    monkeypatch.setattr(dg, "_build_report_data", lambda *_: {})
    monkeypatch.setattr(dg, "_format_report_message", lambda *_: "report")
    monkeypatch.setattr(dg, "Bot", NS(query=NS(get=lambda _id: NS(user_id=9))))
    monkeypatch.setattr(models, "User", NS(query=NS(get=lambda _id: owner)))

    bot = NS(id=5, user_id=9, bot_username="b", get_token=lambda: "tok")
    group = NS(id=1, group_name="G", telegram_group_id="-100", settings=_recipients())
    result = dg._do_send_report(group, bot, "Weekly Report", None)
    assert sorted(sent) == [OWNER_TG, "222"]
    assert len(result["sent"]) == 2


# ── official board: scheduled digest ─────────────────────────────────────────

def test_official_scheduled_digest_dms_owner_once(monkeypatch):
    from backend import official_bot as ob
    from backend import models
    monkeypatch.setattr(ob, "_build_official_digest_text", lambda *_: "report")
    monkeypatch.setattr(models.TelegramBotStarted, "has_started", staticmethod(lambda _id: True))
    monkeypatch.setattr(models, "User", NS(query=NS(get=lambda _id: NS(telegram_user_id=OWNER_TG))))

    bot = _FakeBot()
    _FakeBot.sent = []
    tg = NS(telegram_group_id="-100", owner_user_id=9, settings=_recipients())
    asyncio.run(ob._send_official_digest(bot, tg, days=7))
    assert sorted(_FakeBot.sent) == [OWNER_TG, "222"]


# ── scheduler scan: only groups with a digest on are loaded ──────────────────

def _digest_app():
    from flask import Flask
    from backend.models import db
    import backend.assistant.hub_models  # noqa: F401
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", TESTING=True,
                      SQLALCHEMY_ENGINE_OPTIONS={"connect_args": {"check_same_thread": False}})
    db.init_app(app)
    return app


def _seed_groups():
    from backend.models import db, User, Bot, Group
    u = User(email="d@x.io", full_name="D", auth_provider="email")
    db.session.add(u); db.session.flush()
    b = Bot(user_id=u.id, bot_token="t")
    db.session.add(b); db.session.flush()
    for tg, settings in [("-1", {"digest": {"weekly": True}}), ("-2", {"digest": {"daily": False}}),
                         ("-3", {"other": 1}), ("-4", {"digest": {"monthly": True, "daily": True}})]:
        db.session.add(Group(bot_id=b.id, telegram_group_id=tg, settings=settings))
    db.session.commit()


def test_digest_scan_loads_only_enabled_groups(monkeypatch):
    from backend.models import db
    monkeypatch.delenv("DIGEST_SCAN_LIGHT", raising=False)
    app = _digest_app()
    with app.app_context():
        db.create_all()
        _seed_groups()
        assert sorted(g.telegram_group_id for g in dg._digest_groups()) == ["-1", "-4"]
        monkeypatch.setenv("DIGEST_SCAN_LIGHT", "0")      # kill switch: old full scan
        assert len(dg._digest_groups()) == 4
        db.drop_all()
