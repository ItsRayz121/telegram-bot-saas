"""CAS known-spammer check (cas.py): off without a key, and never in the way of a join.

Run from the repo root:  python -m pytest backend/tests/test_cas.py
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

from backend import cas, join_requests
from backend.models import db, BotEvent, TelegramGroup
import backend.assistant.hub_models  # noqa: F401

CHAT = "-3001"


@pytest.fixture()
def env(monkeypatch):
    monkeypatch.setenv("CAS_API_KEY", "k")
    monkeypatch.delenv("CAS_ENABLED", raising=False)
    cas._cache.clear()
    cas._breaker.update(misses=0, until=0.0)
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", TESTING=True, SECRET_KEY="x")
    db.init_app(app)
    asked = []
    reply = {"status": 200, "ok": True}

    def get(url, params=None, timeout=None, headers=None):
        asked.append((url, params, headers))
        if reply.get("raise"):
            raise TimeoutError("slow")
        return NS(status_code=reply["status"], json=lambda: {"ok": reply["ok"]})
    monkeypatch.setattr(cas.requests, "get", get)
    with app.app_context():
        db.create_all()
        db.session.add(TelegramGroup(telegram_group_id=CHAT, title="G", bot_status="active",
                                     settings={"cas": {"enabled": True, "action": "ban"}}))
        db.session.commit()
        banned = []

        async def ban(chat_id, user_id):
            banned.append(user_id)

        def join(uid=7):
            u = NS(id=uid, username="spam", first_name="S")
            return asyncio.run(cas.enforce_join(app, NS(ban_chat_member=ban), "official", CHAT, u))

        def save(**kw):
            TelegramGroup.query.one().settings = {"cas": {"enabled": True, "action": "ban", **kw}}
            db.session.commit()
        yield NS(app=app, asked=asked, reply=reply, banned=banned, join=join, save=save)


def test_listed_person_is_banned_and_the_answer_is_cached(env):
    assert env.join() is True and env.banned == [7]
    assert env.asked[0][1] == {"user_id": 7} and env.asked[0][2] == {"Authorization": "Bearer k"}
    assert BotEvent.query.one().event_type == "cas_ban"
    env.join()
    assert len(env.asked) == 1


def test_not_listed_or_log_only_joins_normally(env):
    env.reply["ok"] = False
    assert env.join(8) is False
    env.reply["ok"] = True
    env.save(action="log")
    assert env.join(9) is False and env.banned == []
    assert BotEvent.query.one().event_type == "cas_alert"


@pytest.mark.parametrize("status", [200, 404])
def test_many_unlisted_people_never_pause_the_check(env, status):
    env.reply.update(ok=False, status=status)
    for uid in range(50, 70):
        assert env.join(uid) is False
    assert len(env.asked) == 20


def test_nothing_is_sent_without_a_key_a_switch_or_with_the_kill_switch(env, monkeypatch):
    env.save(enabled=False)
    env.join()
    env.save()
    monkeypatch.setenv("CAS_ENABLED", "0")
    env.join()
    monkeypatch.delenv("CAS_ENABLED")
    monkeypatch.setenv("CAS_API_KEY", " ")
    env.join()
    assert env.asked == [] and env.banned == []


@pytest.mark.parametrize("broken", [{"raise": True}, {"status": 401}, {"status": 500}])
def test_cas_trouble_lets_people_in_and_backs_off(env, broken):
    env.reply.update(broken)
    for uid in range(20, 40):
        assert env.join(uid) is False
    assert len(env.asked) == cas.BREAKER_FAILURES and env.banned == []


def test_listed_person_is_declined_at_the_door(env, monkeypatch):
    g = TelegramGroup.query.one()
    g.settings = {"cas": {"enabled": True}, "join_requests": {"enabled": True}}
    db.session.commit()
    declined = []

    async def decline(chat_id, user_id):
        declined.append(user_id)
    req = NS(chat=NS(id=int(CHAT)), from_user=NS(id=7, username="s", first_name="S"), user_chat_id=7)
    asyncio.run(join_requests.on_request(env.app, NS(decline_chat_join_request=decline), "official", req))
    assert declined == [7]
