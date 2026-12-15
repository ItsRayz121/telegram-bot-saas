"""Starboard, boost rewards and leave messages on both bot types."""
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

from backend import boosts, farewell, group_ref, starboard
from backend.models import db, BoostReward, Bot, Group, Member, OfficialMember, StarPost, StarVote, TelegramGroup, User
import backend.assistant.hub_models  # noqa: F401
from backend.routes.community import community_bp

CHAT = "-5003"


@pytest.fixture(params=["official", "custom"])
def env(request, monkeypatch):
    for k in ("STARBOARD_ENABLED", "BOOST_REWARDS_ENABLED", "LEAVE_MESSAGES_ENABLED"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr("backend.middleware.rate_limit._get_redis", lambda: None)
    monkeypatch.setattr("backend.middleware.rate_limit._fallback_check", lambda *a: True)
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", JWT_SECRET_KEY=os.environ["JWT_SECRET_KEY"],
                      SQLALCHEMY_ENGINE_OPTIONS={"poolclass": StaticPool, "connect_args": {"check_same_thread": False}},
                      JWT_TOKEN_LOCATION=["headers"], TESTING=True, SECRET_KEY="x")
    db.init_app(app)
    JWTManager(app)
    app.register_blueprint(community_bp)
    e = NS(app=app, sent=[], edits=[], deleted=[], refuse=None, kind=request.param)

    def call(token, method, timeout=15, **p):
        if method == "editMessageText":
            e.edits.append(p)
            return True, True
        if method == "getChatMember":
            admin = p["chat_id"] == "-1009" and p["user_id"] == 555
            return True, {"status": "administrator" if admin else "left"}
        if method == "getChat":
            return (True, {"id": -1009}) if p["chat_id"] in ("@halloffame", "-1009") else (False, "Bad Request: chat not found")
        if method == "forwardMessage" and not e.refuse:
            e.sent.append(p)
            return True, {"message_id": 900, "forward_origin": {"type": "user", "sender_user": {"id": 7, "first_name": "Ann", "is_bot": False}}}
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
        owner.telegram_user_id = "555"                        # runs @halloffame
        db.session.add_all([owner, other])
        db.session.flush()
        if request.param == "official":
            db.session.add(TelegramGroup(telegram_group_id=CHAT, title="Crypto", owner_user_id=owner.id,
                                         bot_status="active", settings={}))
            db.session.flush()
            db.session.add(OfficialMember(telegram_group_id=CHAT, telegram_user_id="7", xp=1000, level=11,
                                          wallet_address="0xabc"))
            db.session.add(OfficialMember(telegram_group_id=CHAT, telegram_user_id="8", xp=50, level=1))
            e.url, e.bot_key = f"/api/telegram-groups/{CHAT}", "official"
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
            e.url, e.bot_key = f"/api/bots/{bot.id}/groups/{g.id}", f"bot:{bot.id}"
        db.session.commit()
        auth = {"Authorization": f"Bearer {create_access_token(str(owner.id))}"}
        e.stranger = {"Authorization": f"Bearer {create_access_token(str(other.id))}"}
        e.client = client = app.test_client()
        e.api = lambda method, path="", **body: getattr(client, method)(e.url + path, headers=auth, json=body or None)
        e.ref = lambda: group_ref.get(CHAT, e.bot_key)
        yield e
        db.session.remove()




def R(*emojis):
    return [NS(emoji=x) for x in emojis]


def xp_of(e, uid):
    m = (OfficialMember.query.filter_by(telegram_user_id=str(uid)).first() if e.kind == "official"
         else Member.query.filter_by(telegram_user_id=str(uid)).first())
    return m.xp if m else 0


def react(e, msg, uid, old, new):
    with e.app.app_context():
        ref = e.ref()
        cfg = starboard.config(ref.section("starboard"))
        delta = starboard.counts_for(cfg, old, new)
        count = starboard.vote(ref, msg, uid, delta) if delta else None
        if count is not None and count >= cfg["threshold"]:
            post = starboard.claim(ref, msg)
            if post is not None:
                starboard.forward(ref, cfg, post, count)
        return count


def test_starboard_settings(env):
    assert env.api("put", "/starboard", enabled=True, threshold=1).status_code == 400
    assert env.api("put", "/starboard", enabled=True, channel="not a channel!").status_code == 400
    assert env.api("put", "/starboard", enabled=True, channel="@nochannel").status_code == 400
    r = env.api("put", "/starboard", enabled=True, threshold=3, emoji="⭐", channel="@halloffame", xp=25)
    assert r.status_code == 200 and r.get_json()["settings"]["channel"] == "-1009"
    assert env.client.get(env.url + "/starboard", headers=env.stranger).status_code == 404


def test_starboard_channel_must_be_one_the_owner_runs(env):
    """The bot may admin other customers' channels: never post into one the owner doesn't run."""
    def link(tg_id):
        User.query.filter_by(email="a@x.io").update({"telegram_user_id": tg_id})
        db.session.commit()
        db.session.expire_all()
    link("556")
    r = env.api("put", "/starboard", enabled=True, channel="@halloffame")
    assert r.status_code == 400 and "admin of that channel" in r.get_json()["error"]
    link(None)
    r = env.api("put", "/starboard", enabled=True, channel="@halloffame")
    assert r.status_code == 400 and "Connect your Telegram" in r.get_json()["error"]


def test_counts_only_the_chosen_emoji_once_per_person(env):
    cfg = starboard.config({"emoji": "⭐"})
    assert starboard.counts_for(cfg, [], R("⭐")) == 1
    assert starboard.counts_for(cfg, R("⭐"), R("⭐", "🔥")) == 0
    assert starboard.counts_for(cfg, R("⭐"), R("🔥")) == -1
    anyone = starboard.config({})
    assert starboard.counts_for(anyone, [], R("🔥")) == 1 and starboard.counts_for(anyone, R("🔥"), R("👍")) == 0


def test_forwards_once_at_the_threshold_and_pays_the_author(env):
    env.api("put", "/starboard", enabled=True, threshold=2, emoji="", xp=25, channel="@halloffame")
    with env.app.app_context():
        before = xp_of(env, 7)
    assert react(env, 50, 1, [], R("🔥")) == 1
    assert react(env, 50, 1, [], R("🔥")) == 1                  # the same person again
    assert react(env, 50, 2, [], R("👍")) == 2
    assert react(env, 50, 3, [], R("👍")) == 3                  # past the threshold: not again
    forwards = [p for p in env.sent if "from_chat_id" in p]
    assert len(forwards) == 1 and forwards[0]["chat_id"] == "-1009" and forwards[0]["message_id"] == 50
    with env.app.app_context():
        assert xp_of(env, 7) == before + 25
        p = StarPost.query.one()
        assert (p.posted_message_id, p.author_name, p.count) == (900, "Ann", 2)
    data = env.api("get", "/starboard").get_json()
    assert data["posts"][0]["author"] == "Ann"


def test_gives_up_after_three_failed_forwards(env):
    env.api("put", "/starboard", enabled=True, threshold=2, topic_id=55)
    env.refuse = "Bad Request: message to forward not found"
    for uid in range(1, 7):
        react(env, 60, uid, [], R("🔥"))
    with env.app.app_context():
        p = StarPost.query.one()
        assert p.attempts == 3 and p.posted_message_id is None
    assert not [x for x in env.sent if "from_chat_id" in x]


def test_boost_rewarded_once(env):
    env.api("put", "/boosts", enabled=True, xp=150, message="Thanks {name}! +{xp}")
    with env.app.app_context():
        before = xp_of(env, 7)
        assert boosts.reward(env.ref(), "b1", 7, "Ann") == "Thanks Ann! +150"
        assert boosts.reward(env.ref(), "b1", 7, "Ann") is None
        assert xp_of(env, 7) == before + 150 and BoostReward.query.count() == 1
    assert env.api("put", "/boosts", enabled=True, xp=9000).status_code == 400
    assert env.api("get", "/boosts").get_json()["boosts"][0]["name"] == "Ann"


def test_boost_again_and_again_is_capped(env):
    env.api("put", "/boosts", enabled=True, xp=100)
    with env.app.app_context():
        before = xp_of(env, 7)
        texts = [boosts.reward(env.ref(), f"again{i}", 7, "Ann") for i in range(boosts.PAID_PER_MONTH + 2)]
        assert xp_of(env, 7) == before + 100 * boosts.PAID_PER_MONTH
        assert texts[-1] is None and texts[0]


def test_boost_off_pays_nothing(env, monkeypatch):
    with env.app.app_context():
        assert boosts.reward(env.ref(), "b2", 7, "Ann") is None
    env.api("put", "/boosts", enabled=True)
    monkeypatch.setenv("BOOST_REWARDS_ENABLED", "0")
    with env.app.app_context():
        assert boosts.reward(env.ref(), "b3", 7, "Ann") is None
        assert BoostReward.query.count() == 0


def test_leave_note_only_for_people_who_leave_themselves(env):
    ann, admin = NS(id=7, is_bot=False, first_name="Ann", username=None), NS(id=1, is_bot=False, first_name="Boss", username=None)
    on = {"leave": {"enabled": True, "message": "Bye {name}", "delete_after": 60}}
    assert farewell.note_for(on, NS(left_chat_member=ann, from_user=ann)) == ("Bye Ann", 60)
    assert farewell.note_for(on, NS(left_chat_member=ann, from_user=admin)) is None
    assert farewell.note_for({}, NS(left_chat_member=ann, from_user=ann)) is None
    assert env.api("put", "/leave", enabled=True, delete_after=42).status_code == 400
    r = env.api("put", "/leave", enabled=True, delete_after=0, message="Bye {name}")
    assert r.status_code == 200 and r.get_json()["settings"]["delete_after"] == 0
