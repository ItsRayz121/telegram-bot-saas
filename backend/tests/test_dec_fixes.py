"""Dec 2026 fixes: settings save echo, report DMs, fake forum topics, official webhooks.

Run from the repo root:  python -m pytest backend/tests/test_dec_fixes.py
Telegram is faked everywhere.
"""
import asyncio
import os
from types import SimpleNamespace as NS

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-with-enough-length-1234")
os.environ.setdefault("ENCRYPTION_KEY", "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmE=")
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
from flask import Flask

from backend import report_notify as rn
from backend import forum_topics as ft
from backend.models import db, GroupForumTopic


# ── settings save: the page echoes command_table back ────────────────────────

def test_command_table_echo_no_longer_fails_the_save():
    from backend.routes.settings import clean_settings_payload
    current = {"command_table": {"xp": {"seconds": 10}}, "welcome": {"enabled": True}}
    sent = {"command_table": {"xp": {"seconds": 99}}, "welcome": {"enabled": False}}
    cleaned, unknown = clean_settings_payload(sent, current)
    assert unknown == set()
    assert "command_table" not in cleaned          # dedicated endpoint owns it: a stale copy is dropped
    assert cleaned["welcome"] == {"enabled": False}


def test_unknown_keys_echoed_unchanged_are_dropped_but_new_ones_still_rejected():
    from backend.routes.settings import clean_settings_payload
    current = {"server_note": {"a": 1}}
    cleaned, unknown = clean_settings_payload({"server_note": {"a": 1}, "welcome": {}}, current)
    assert unknown == set() and "server_note" not in cleaned
    _, unknown = clean_settings_payload({"server_note": {"a": 2}, "bogus": 1}, current)
    assert unknown == {"server_note", "bogus"}


# ── report DMs ───────────────────────────────────────────────────────────────

class FakeBot:
    def __init__(self, admins, blocked=()):
        self.admins = admins
        self.blocked = set(blocked)
        self.sent = []

    async def get_chat_administrators(self, chat_id):
        return [NS(user=u) for u in self.admins]

    async def send_message(self, chat_id, text, **kw):
        if chat_id in self.blocked:
            raise RuntimeError("Forbidden: bot can't initiate conversation with a user")
        self.sent.append(chat_id)


ADMINS = [NS(id=1, username="alice", is_bot=False), NS(id=2, username="bob", is_bot=False),
          NS(id=3, username="helperbot", is_bot=True)]


def run(coro):
    return asyncio.run(coro)


def test_all_mode_dms_every_human_admin_and_skips_those_who_never_started_the_bot():
    bot = FakeBot(ADMINS, blocked={2})
    n = run(rn.dm_report_admins(bot, -100, {"notify_admins": "all"}, "hi"))
    assert bot.sent == [1] and n == 1


def test_selected_mode_only_dms_the_chosen_admins_ids_or_usernames():
    bot = FakeBot(ADMINS)
    n = run(rn.dm_report_admins(bot, -100, {"notify_admins": "selected",
                                             "selected_admin_ids": ["2", "@alice", "2", "@nobody"]}, "hi"))
    assert sorted(bot.sent) == [1, 2] and n == 2


def test_kill_switch_stops_report_dms(monkeypatch):
    monkeypatch.setenv("REPORT_ADMIN_DMS", "off")
    bot = FakeBot(ADMINS)
    assert run(rn.dm_report_admins(bot, -100, {}, "hi")) == 0 and bot.sent == []


def test_repeated_reports_from_one_member_dm_admins_once_a_minute():
    rn._last_batch.clear()
    bot = FakeBot(ADMINS)
    assert run(rn.dm_report_admins(bot, -100, {}, "hi", reporter_id=42)) == 2
    assert run(rn.dm_report_admins(bot, -100, {}, "hi", reporter_id=42)) == 0
    # Another member's report still goes through.
    assert run(rn.dm_report_admins(bot, -100, {}, "hi", reporter_id=43)) == 2


# ── forum topics: reply threads in normal groups are not topics ──────────────

@pytest.fixture
def app():
    a = Flask(__name__)
    a.config["SQLALCHEMY_DATABASE_URI"] = "sqlite://"
    a.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    db.init_app(a)
    with a.app_context():
        GroupForumTopic.__table__.create(db.engine)
        yield a
        db.session.remove()


def _seed(chat):
    for tid in (57740, 61239):
        db.session.add(GroupForumTopic(telegram_group_id=chat, thread_id=tid, name=f"Topic {tid}"))
    db.session.commit()


def test_non_forum_group_returns_no_topics_and_purges_the_fake_ones(app, monkeypatch):
    ft._cache.clear()
    monkeypatch.setattr(ft, "chat_is_forum", lambda token, chat: False)
    _seed("-1001")
    owner = NS(settings={"command_routing": {"topics": [
        {"thread_id": "57740", "name": "Topic 57740"}, {"thread_id": "9", "name": "Announcements"}]}})
    assert ft.topics_for(db, owner, "-1001", "tok") == []
    assert GroupForumTopic.query.filter_by(telegram_group_id="-1001").count() == 0
    assert owner.settings["command_routing"]["topics"] == [{"thread_id": "9", "name": "Announcements"}]


def test_forum_group_or_unknown_keeps_its_topics(app, monkeypatch):
    _seed("-1002")
    for answer in (True, None):
        monkeypatch.setattr(ft, "chat_is_forum", lambda token, chat, a=answer: a)
        assert len(ft.topics_for(db, NS(settings={}), "-1002", "tok")) == 2


def _fake_get(monkeypatch, answers, calls):
    class R:
        def __init__(self, v):
            self.v = v

        def json(self):
            return {"ok": True, "result": {"is_forum": self.v}}

    monkeypatch.setattr(ft.requests, "get", lambda *a, **k: calls.append(1) or R(answers[len(calls) - 1]))


def test_chat_is_forum_caches_yes_but_always_rechecks_no(monkeypatch):
    ft._cache.clear()
    calls = []
    _fake_get(monkeypatch, [True, True], calls)
    assert ft.chat_is_forum("tok", "-1003") is True
    assert ft.chat_is_forum("tok", "-1003") is True
    assert len(calls) == 1
    calls.clear()
    # A group that turns Topics on right after a "no" is seen at once.
    _fake_get(monkeypatch, [False, True], calls)
    assert ft.chat_is_forum("tok", "-1004") is False
    assert ft.chat_is_forum("tok", "-1004") is True
    assert len(calls) == 2


def test_second_owner_still_gets_its_fake_entries_cleaned(app, monkeypatch):
    # The official bot already deleted the shared rows; the custom bot's settings
    # still list "Topic N" entries and must be cleaned too.
    monkeypatch.setattr(ft, "chat_is_forum", lambda token, chat: False)
    owner = NS(settings={"command_routing": {"topics": [{"thread_id": "61239", "name": "Topic 61239"}]}})
    assert ft.topics_for(db, owner, "-1005", "tok") == []
    assert owner.settings["command_routing"]["topics"] == []


def test_no_rows_and_no_fake_entries_skips_telegram(app, monkeypatch):
    monkeypatch.setattr(ft, "chat_is_forum", lambda token, chat: (_ for _ in ()).throw(AssertionError("asked")))
    assert ft.topics_for(db, NS(settings={}), "-1006", "tok") == []


# ── webhooks: template rendering shared by both bots ─────────────────────────

def test_webhook_template_fills_name_payload_and_single_keys():
    from backend.routes.webhooks import _render, _parse_payload
    hook = NS(name="BTC alert", message_template="{name}: {coin} {price}\n{payload}")
    msg = _render(hook, _parse_payload(b'{"coin":"BTC","price":"97,250"}'))
    assert msg.startswith("BTC alert: BTC 97,250\n")
    assert "*coin:* BTC" in msg
    assert _parse_payload(b"not json") == {} and _parse_payload(b"[1,2]") == {}
