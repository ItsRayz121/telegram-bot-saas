"""Edited messages go through AutoMod on the official and the custom bots.

A spammer can post "hi" and edit it into a scam link; before this, no bot looked at
the edit. Only content rules run on an edit: flood and slow-mode counters do not.
"""
import asyncio
import os
from datetime import datetime, timezone
from types import SimpleNamespace as NS

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-with-enough-length-1234")
os.environ.setdefault("ENCRYPTION_KEY", "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmE=")
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
from telegram import Chat, Location, Message, Update, User
from telegram.ext import MessageHandler, filters

from backend import official_bot
from backend.bot_features import moderation
from backend.bot_features.moderation import ModerationSystem, _event_log, is_moderatable_edit

NOW = datetime(2026, 12, 11, tzinfo=timezone.utc)
LINKS = {"enabled": True, "external_links": {"enabled": True, "action": "delete"},
         "spam": {"enabled": True, "max_messages": 1, "time_window_seconds": 60}}


@pytest.fixture(autouse=True)
def _clean():
    _event_log.clear()
    official_bot._spam_tracker.clear()
    yield


def _msg(text, mid=1, edit=True, **kw):
    return Message(message_id=mid, date=NOW, chat=Chat(-100, "supergroup", title="G"),
                   from_user=User(7, "Sam", False, username="sam"), text=text,
                   edit_date=NOW if edit else None, **kw)


class _Bot:
    def __init__(self, status="member"):
        self.status = status

    async def get_chat_member(self, *a, **k):
        return NS(status=self.status)


def _official(monkeypatch, message, cfg=LINKS, status="member", edited=True):
    hits = []

    async def execute(bot, m, gid, app, rule, action, **kw):
        hits.append((rule, action))
    monkeypatch.setattr(official_bot, "_automod_execute", execute)
    blocked = asyncio.run(official_bot._automod_check(_Bot(status), message, cfg, "-100", None, edited=edited))
    return blocked, hits


def test_official_link_added_by_edit_is_removed(monkeypatch):
    assert _official(monkeypatch, _msg("https://scam.example/x")) == (True, [("external_links", "delete")])


def test_official_admin_edit_is_ignored(monkeypatch):
    assert _official(monkeypatch, _msg("https://scam.example/x"), status="administrator") == (False, [])


def test_official_edits_never_count_as_flood(monkeypatch):
    for mid in range(1, 6):
        assert _official(monkeypatch, _msg("hello", mid)) == (False, [])
    assert official_bot._spam_tracker == {}
    # new messages still do
    _official(monkeypatch, _msg("hello", 10, edit=False), edited=False)
    assert _official(monkeypatch, _msg("hello", 11, edit=False), edited=False)[1] == [("spam", "mute")]


def _custom(monkeypatch, message, edited=True):
    ms = ModerationSystem(NS())
    hits = []

    async def execute(bot, m, group, action, **kw):
        hits.append((kw.get("reason"), action))
    monkeypatch.setattr(ms, "execute_automod_action", execute)
    monkeypatch.setattr("backend.bot_features.raid_guard.note_message",
                        lambda *a: hits.append("raid-counter") or False)
    group = NS(id=1, settings={"automod": LINKS})
    return asyncio.run(ms.check_automod(_Bot(), message, group, edited=edited)), hits, ms


def test_custom_link_added_by_edit_is_removed(monkeypatch):
    blocked, hits, _ = _custom(monkeypatch, _msg("https://scam.example/x"))
    assert blocked is True and len(hits) == 1 and hits[0][1] == "delete"


def test_custom_edit_skips_flood_and_raid_counters(monkeypatch):
    blocked, hits, ms = _custom(monkeypatch, _msg("hello"))
    assert blocked is False and hits == [] and ms._spam_tracker == {}


def test_live_location_updates_are_not_moderated():
    moving = Message(message_id=1, date=NOW, chat=Chat(-100, "supergroup"), from_user=User(7, "S", False),
                     edit_date=NOW, location=Location(1.0, 2.0, live_period=600))
    assert is_moderatable_edit(moving) is False
    assert is_moderatable_edit(_msg("x")) is True
    assert is_moderatable_edit(None) is False


def test_edit_filter_matches_only_edits():
    handler = MessageHandler(filters.UpdateType.EDITED_MESSAGE
                             & (filters.ChatType.GROUP | filters.ChatType.SUPERGROUP), None)
    assert handler.check_update(Update(1, edited_message=_msg("/ask x")))
    assert not handler.check_update(Update(2, message=_msg("x", edit=False)))


def _app(automod):
    from flask import Flask
    from backend.models import TelegramGroup, db
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", SQLALCHEMY_TRACK_MODIFICATIONS=False)
    db.init_app(app)
    with app.app_context():
        TelegramGroup.__table__.create(db.engine)
        db.session.add(TelegramGroup(telegram_group_id="-100", title="G", settings={"automod": automod}))
        db.session.commit()
    return app


@pytest.mark.parametrize("automod,switch,expected", [
    (LINKS, "1", 1), (LINKS, "0", 0), ({**LINKS, "enabled": False}, "1", 0)])
def test_official_handler_end_to_end(monkeypatch, automod, switch, expected):
    monkeypatch.setenv("EDIT_MODERATION_ENABLED", switch)
    hits = []

    async def execute(*a, **k):
        hits.append(a[4])
    monkeypatch.setattr(official_bot, "_automod_execute", execute)
    ctx = NS(bot=_Bot(), bot_data={"flask_app": _app(automod)})
    asyncio.run(official_bot.on_edited_message(
        Update(1, edited_message=_msg("https://scam.example/x")), ctx))
    assert len(hits) == expected


def test_custom_handler_end_to_end(monkeypatch):
    from backend.bot_manager import BotInstance
    seen = []

    class Mod:
        async def check_automod(self, bot, message, group, edited=False):
            seen.append((message.text, edited))

    async def group(*a, **k):
        return NS(settings={"automod": {"enabled": True}})
    me = NS(bot_id=1, app_context=None, moderation=Mod(), _get_or_create_group=group)
    upd = Update(1, edited_message=_msg("now spam"))
    asyncio.run(BotInstance.handle_edited_message(me, upd, NS(bot=None)))
    monkeypatch.setenv("EDIT_MODERATION_ENABLED", "0")
    asyncio.run(BotInstance.handle_edited_message(me, upd, NS(bot=None)))
    assert seen == [("now spam", True)]
