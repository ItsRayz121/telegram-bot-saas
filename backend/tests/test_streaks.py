"""Activity streaks (streaks.py) on both bot types: counting days, milestones, time zones, highlights."""
import base64
import os
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-" + "j" * 40)                       # throwaway, built at runtime
os.environ.setdefault("ENCRYPTION_KEY", base64.urlsafe_b64encode(b"t" * 32).decode())
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token
from sqlalchemy.pool import StaticPool

from backend import group_ref, rewards, streaks
from backend.models import (db, ActivityStreak, Bot, Group, Member, OfficialMember, QuizAnswer, RewardRedemption,
                            TelegramGroup, User)
import backend.assistant.hub_models  # noqa: F401
from backend.routes.rewards import rewards_bp

CHAT = "-5003"


@pytest.fixture(params=["official", "custom"])
def env(request, monkeypatch):
    monkeypatch.delenv("STREAKS_ENABLED", raising=False)
    streaks._seen.clear()
    monkeypatch.setattr("backend.middleware.rate_limit._get_redis", lambda: None)
    monkeypatch.setattr("backend.middleware.rate_limit._fallback_check", lambda *a: True)
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", JWT_SECRET_KEY=os.environ["JWT_SECRET_KEY"],
                      SQLALCHEMY_ENGINE_OPTIONS={"poolclass": StaticPool, "connect_args": {"check_same_thread": False}},
                      JWT_TOKEN_LOCATION=["headers"], TESTING=True, SECRET_KEY="x")
    db.init_app(app)
    JWTManager(app)
    app.register_blueprint(rewards_bp)
    e = NS(app=app, sent=[], edits=[], deleted=[], refuse=None, kind=request.param)

    def call(token, method, timeout=15, **p):
        if method == "editMessageText":
            e.edits.append(p)
            return True, True
        if method == "deleteMessage":
            e.deleted.append(p["message_id"])
            return True, True
        if e.refuse:
            return False, e.refuse
        e.sent.append(p)
        return True, {"message_id": 600 + len(e.sent)}
    monkeypatch.setattr(group_ref, "telegram_call", call)
    with app.app_context():
        db.create_all()
        owner, other = (User(email=f"{n}@x.io", full_name=n, auth_provider="email") for n in "ab")
        owner.subscription_tier = "pro"
        db.session.add_all([owner, other])
        db.session.flush()
        if request.param == "official":
            db.session.add(TelegramGroup(telegram_group_id=CHAT, title="Crypto", owner_user_id=owner.id,
                                         bot_status="active", settings={}))
            db.session.flush()
            db.session.add(OfficialMember(telegram_group_id=CHAT, telegram_user_id="7", xp=1000, level=11,
                                          wallet_address="0xabc"))
            db.session.add(OfficialMember(telegram_group_id=CHAT, telegram_user_id="8", xp=50, level=1))
            e.url, e.bot_key = f"/api/telegram-groups/{CHAT}/streaks", "official"
        else:
            bot = Bot(user_id=owner.id, bot_username="my_bot", bot_token="x", is_active=True)
            bot.set_token("1:abc")
            db.session.add(bot)
            db.session.flush()
            g = Group(bot_id=bot.id, telegram_group_id=CHAT, group_name="Crypto", settings={})
            db.session.add(g)
            db.session.flush()
            db.session.add(Member(group_id=g.id, telegram_user_id="7", xp=1000, level=11, wallet_address="0xabc"))
            db.session.add(Member(group_id=g.id, telegram_user_id="8", xp=50, level=1))
            e.url, e.bot_key = f"/api/bots/{bot.id}/groups/{g.id}/streaks", f"bot:{bot.id}"
        db.session.commit()
        auth = {"Authorization": f"Bearer {create_access_token(str(owner.id))}"}
        e.stranger = {"Authorization": f"Bearer {create_access_token(str(other.id))}"}
        e.client = client = app.test_client()
        e.api = lambda method, path="", **body: getattr(client, method)(e.url + path, headers=auth, json=body or None)
        e.ref = lambda: group_ref.get(CHAT, e.bot_key)
        yield e
        db.session.remove()




ON = {"streaks": {"enabled": True, "announce": True, "milestones": [{"days": 2, "xp": 0}, {"days": 3, "xp": 40}]}}
D0 = datetime(2026, 12, 10, 12, 0)


def xp_of(e, uid):
    m = (OfficialMember.query.filter_by(telegram_user_id=str(uid)).first() if e.kind == "official"
         else Member.query.filter_by(telegram_user_id=str(uid)).first())
    return m.xp


def day(e, n, uid=7, settings=ON, tz="UTC", hour=0):
    with e.app.app_context():
        return streaks.touch(CHAT, e.bot_key, uid, "ann", settings, tz, D0 + timedelta(days=n, hours=hour))


def test_settings_are_checked(env):
    assert env.api("put", "", enabled=True, milestones=[{"days": 1, "xp": 5}]).status_code == 400
    assert env.api("put", "", enabled=True, milestones=[{"days": 5, "xp": 5000}]).status_code == 400
    assert env.api("put", "", enabled=True, milestones=[{"days": 5, "xp": 5}, {"days": 5, "xp": 9}]).status_code == 400
    r = env.api("put", "", enabled=True, announce=False, milestones=[{"days": 30, "xp": 100}, {"days": 7, "xp": 20}])
    assert r.status_code == 200
    s = r.get_json()["settings"]
    assert s["enabled"] and not s["announce"] and [m["days"] for m in s["milestones"]] == [7, 30]
    assert env.client.get(env.url, headers=env.stranger).status_code == 404


def test_off_counts_nothing(env):
    assert day(env, 0, settings={}) is None
    with env.app.app_context():
        assert ActivityStreak.query.count() == 0


def test_days_in_a_row_and_milestones(env):
    with env.app.app_context():
        before = xp_of(env, 7)
    assert day(env, 0) is None
    assert day(env, 0, hour=5) is None                         # same day: from memory
    note = day(env, 1)
    assert "2 days in a row" in note and "XP" not in note       # a 0-XP milestone is only announced
    streaks._seen.clear()
    assert day(env, 1, hour=2) is None                         # same day again, even after a restart
    note = day(env, 2)
    assert "3 days in a row" in note and "+40 XP" in note
    with env.app.app_context():
        assert xp_of(env, 7) == before + 40
        row = ActivityStreak.query.one()
        assert (row.current, row.best) == (3, 3)
    assert day(env, 5) is None                                 # missed two days: starts again
    with env.app.app_context():
        row = ActivityStreak.query.one()
        assert (row.current, row.best) == (1, 3)


def test_days_follow_the_group_time_zone(env):
    # D0 is 10 Dec 12:00 UTC. In Tokyo (UTC+9): 22:00 UTC 10 Dec and 10:00 UTC 11 Dec are both 11 Dec,
    # though they are two different days in UTC; 22:00 UTC 11 Dec is 12 Dec there, the next day.
    with env.app.app_context():
        streaks.touch(CHAT, env.bot_key, 7, "ann", ON, "Asia/Tokyo", D0 + timedelta(hours=10))
        streaks.touch(CHAT, env.bot_key, 7, "ann", ON, "Asia/Tokyo", D0 + timedelta(hours=22))
        assert ActivityStreak.query.one().current == 1
        streaks.touch(CHAT, env.bot_key, 7, "ann", ON, "Asia/Tokyo", D0 + timedelta(days=1, hours=10))
        assert ActivityStreak.query.one().current == 2


def test_quiet_milestone_and_kill_switch(env, monkeypatch):
    quiet = {"streaks": {**ON["streaks"], "announce": False}}
    day(env, 0, settings=quiet)
    day(env, 1, settings=quiet)
    assert day(env, 2, settings=quiet) is None
    monkeypatch.setenv("STREAKS_ENABLED", "0")
    assert day(env, 3) is None
    with env.app.app_context():
        assert ActivityStreak.query.one().current == 3


def test_dashboard_and_highlights(env):
    for n in range(3):
        day(env, n)
        day(env, n, uid=8)
    with env.app.app_context():
        db.session.add(QuizAnswer(round_id=1, chat_id=CHAT, bot_key=env.bot_key, user_id=7, name="*ann*", choice=0,
                                  is_correct=True))
        db.session.add(RewardRedemption(reward_id=1, chat_id=CHAT, bot_key=env.bot_key, user_id=7, reward_name="X",
                                        cost=1, status="done"))
        db.session.commit()
        lines = streaks.highlights(CHAT, env.bot_key, "UTC")
    # The streak rows end on 12 Dec 2026, so "alive" depends on today; the dashboard counts what is alive.
    data = env.api("get").get_json()
    assert data["settings"]["enabled"] is False and len(data["best"]) == 2 and data["best"][0]["days"] == 3
    assert any(l.startswith("🧠 Quiz: ann 1 right") for l in lines)
    assert "🛍 Rewards bought: 1" in lines
