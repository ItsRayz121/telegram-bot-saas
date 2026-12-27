"""Scheduled jobs that no longer download whole group settings, and the fake-topic clean-up."""
import os

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-with-enough-length-1234")
os.environ.setdefault("ENCRYPTION_KEY", "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmE=")
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest  # noqa: E402
from flask import Flask  # noqa: E402

import backend.assistant.hub_models  # noqa: E402,F401 - its tables are needed when this file runs alone
from backend import forum_topics as ft, night_mode  # noqa: E402
from backend.models import db, GroupForumTopic, TelegramGroup  # noqa: E402


@pytest.fixture
def app():
    a = Flask(__name__)
    a.config["SQLALCHEMY_DATABASE_URI"] = "sqlite://"
    db.init_app(a)
    with a.app_context():
        db.create_all()
        yield a
        db.session.remove()


def add(chat, settings, **kw):
    tg = TelegramGroup(telegram_group_id=chat, title=f"G{chat}", settings=settings, **kw)
    db.session.add(tg)
    db.session.commit()
    return tg.id


def topics_of(gid):
    db.session.expire_all()
    return db.session.get(TelegramGroup, gid).settings["command_routing"]["topics"]


FAKE = [{"thread_id": str(n), "name": f"Topic {n}"} for n in (57740, 61239)]
REAL = {"thread_id": "9", "name": "Announcements"}


def routing(*topics):
    return {"command_routing": {"topics": list(topics), "commands": {"/xp": {"scope": "all_group"}}}, "keep": 1}


def test_only_fake_topics_of_non_forum_groups_are_removed(app, monkeypatch):
    normal, forum, unknown = add("-1", routing(*FAKE, REAL)), add("-2", routing(*FAKE)), add("-3", routing(*FAKE))
    clean = add("-4", {"automod": {}})
    db.session.add(GroupForumTopic(telegram_group_id="-1", thread_id=57740, name="Topic 57740"))
    db.session.commit()
    asked = []
    monkeypatch.setattr(ft, "chat_is_forum",
                        lambda _t, chat: asked.append(chat) or {"-1": False, "-2": True, "-3": None}[chat])
    assert ft.clean_fake_topics() == 1
    assert topics_of(normal) == [REAL]
    assert topics_of(forum) == FAKE and topics_of(unknown) == FAKE      # a forum, or could not ask
    s = db.session.get(TelegramGroup, normal).settings
    assert s["keep"] == 1 and s["command_routing"]["commands"] == {"/xp": {"scope": "all_group"}}
    assert GroupForumTopic.query.count() == 0 and "-4" not in asked and clean
    assert ft.clean_fake_topics() == 0                                   # nothing left to do


def test_forums_never_block_the_groups_behind_them(app, monkeypatch):
    for n in range(5):
        add(f"-1{n}", routing(REAL))
    gid = add("-20", routing(*FAKE))
    monkeypatch.setattr(ft, "chat_is_forum", lambda _t, chat: chat != "-20")
    assert any(ft.clean_fake_topics(limit=2) for _ in range(200)) and topics_of(gid) == []


def test_fake_topic_cleanup_kill_switch(app, monkeypatch):
    gid = add("-1", routing(*FAKE))
    monkeypatch.setattr(ft, "chat_is_forum", lambda *_: False)
    monkeypatch.setenv("FAKE_TOPIC_CLEANUP_ENABLED", "0")
    assert ft.clean_fake_topics() == 0 and topics_of(gid) == FAKE


def test_night_mode_light_scan_gives_the_same_targets(app, monkeypatch):
    nm = {"enabled": True, "close_time": "23:00", "timezone": "Asia/Karachi"}
    add("-1", {"night_mode": nm, "timezone": "UTC", "big": "x" * 5000}, timezone="Europe/Paris")
    add("-2", {"night_mode": {"enabled": False}})
    add("-3", {"night_mode": nm}, is_disabled=True, bot_status="removed")

    def targets():
        return sorted((c, k, night_mode.config(s), tz, t, r, u) for c, k, s, tz, t, r, u in night_mode._targets())
    light = targets()
    assert "big" not in night_mode._enabled_rows(TelegramGroup)[0].settings       # really the light path
    monkeypatch.setenv("NIGHT_MODE_SCAN_LIGHT", "0")
    assert light == targets() and [t[0] for t in light] == ["-1", "-3"]


@pytest.mark.parametrize("switch", ["1", "0"])
def test_official_digest_goes_only_to_groups_with_one_on(app, monkeypatch, switch):
    from types import SimpleNamespace as NS
    from backend import app as app_mod, official_bot
    monkeypatch.setenv("DIGEST_SCAN_LIGHT", switch)
    add("-1", {"digest": {"daily": True}}, owner_user_id=1, bot_status="active")
    add("-2", {"digest": {"daily": False}}, owner_user_id=1, bot_status="active")
    add("-3", {}, owner_user_id=1, bot_status="active")
    sent = []

    async def fake_send(_bot, tg, days):
        return None
    monkeypatch.setattr(official_bot, "_send_official_digest", fake_send)
    monkeypatch.setattr(official_bot, "_runner", NS(application=NS(bot=1), loop=NS(is_running=lambda: True)))

    def run(coro, _loop):
        coro.close()
        sent.append(1)
        return NS(result=lambda timeout: None)
    import asyncio
    monkeypatch.setattr(asyncio, "run_coroutine_threadsafe", run)
    app_mod._run_official_group_digests(app)
    assert len(sent) == 1
    db.session.expire_all()
    assert TelegramGroup.query.filter_by(telegram_group_id="-1").first().settings["digest"]["last_daily"]
