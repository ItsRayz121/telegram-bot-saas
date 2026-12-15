"""Skill mini-games (games.py) on both bot types: unscramble, guess the number, the dashboard."""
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

import random

from backend import games, group_ref
from backend.models import db, Bot, GameGuess, GameRound, Group, Member, OfficialMember, TelegramGroup, User
import backend.assistant.hub_models  # noqa: F401
from backend.routes.games import games_bp

CHAT = "-5003"


@pytest.fixture(params=["official", "custom"])
def env(request, monkeypatch):
    monkeypatch.delenv("GAMES_ENABLED", raising=False)
    games._live_cache.clear()
    monkeypatch.setattr("backend.middleware.rate_limit._get_redis", lambda: None)
    monkeypatch.setattr("backend.middleware.rate_limit._fallback_check", lambda *a: True)
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", JWT_SECRET_KEY=os.environ["JWT_SECRET_KEY"],
                      SQLALCHEMY_ENGINE_OPTIONS={"poolclass": StaticPool, "connect_args": {"check_same_thread": False}},
                      JWT_TOKEN_LOCATION=["headers"], TESTING=True, SECRET_KEY="x")
    db.init_app(app)
    JWTManager(app)
    app.register_blueprint(games_bp)
    e = NS(app=app, sent=[], edits=[], deleted=[], refuse=None, kind=request.param)

    def call(token, method, timeout=15, **p):
        if method == "editMessageText":
            e.edits.append(p)
            return True, True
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




def xp_of(e, uid):
    m = (OfficialMember.query.filter_by(telegram_user_id=str(uid)).first() if e.kind == "official"
         else Member.query.filter_by(telegram_user_id=str(uid)).first())
    return m.xp if m else 0


def start(e, kind, xp=30, seed=1, **extra):
    with e.app.app_context():
        return games.start(e.ref(), kind, 5, xp, rng=random.Random(seed), **extra)


def say(e, uid, text, name="Ann"):
    with e.app.app_context():
        return games.answer(CHAT, e.bot_key, uid, name, text)


def finish(e):
    with e.app.app_context():
        return games.run_due(datetime.utcnow() + timedelta(minutes=6))


def test_unscramble_first_right_answer_wins_once(env):
    g = start(env, "unscramble")
    assert g["answer"] is None                                   # never shown while live
    with env.app.app_context():
        word = GameRound.query.one().answer
        before = xp_of(env, 7)
    assert "Unscramble" in env.sent[-1]["text"] and word.upper() not in env.sent[-1]["text"]
    assert say(env, 8, "nope") is None
    assert say(env, 7, word.capitalize() + "!").startswith("🎉 Ann got it")
    assert say(env, 8, word) is None                             # already won
    with env.app.app_context():
        assert xp_of(env, 7) == before + 30
        assert GameRound.query.one().status == "won"
    assert finish(env) == 0


def test_number_closest_wins_earliest_on_tie_three_tries(env):
    start(env, "number")
    with env.app.app_context():
        target = int(GameRound.query.one().answer)
        before = xp_of(env, 8)
    near = target - 1 if target > 1 else target + 1
    far = 1 if target > 50 else 100
    for uid, v in ((7, far), (7, far), (7, far), (7, target)):   # the 4th try is ignored
        assert say(env, uid, str(v)) is None
    say(env, 8, str(near))
    with env.app.app_context():
        assert GameGuess.query.filter_by(user_id=7).count() == 3
    assert finish(env) == 1
    assert "was closest" in env.sent[-1]["text"]
    with env.app.app_context():
        assert GameRound.query.one().winner_id == 8 and xp_of(env, 8) == before + 30


def test_only_one_game_at_a_time_and_stop(env):
    start(env, "number")
    r = env.api("post", "/games", kind="unscramble", minutes=5, xp=10)
    assert r.status_code == 409
    gid = env.api("get", "/games").get_json()["games"][0]["id"]
    assert env.api("post", f"/games/{gid}/stop").status_code == 200
    assert say(env, 7, "50") is None
    assert env.api("post", "/games", kind="dice", minutes=5, xp=10).status_code == 400
    assert env.api("post", "/games", kind="number", minutes=7, xp=10).status_code == 400
    assert env.api("post", "/games", kind="number", minutes=5, xp=9999).status_code == 400
    assert env.client.get(env.url + "/games", headers=env.stranger).status_code == 404


def test_custom_words_only(env):
    assert env.api("put", "/games/words", words="moon, comet", only_mine=True).status_code == 200
    assert env.api("put", "/games/words", words=["ok", "x1"]).status_code == 400
    start(env, "unscramble", seed=3)
    with env.app.app_context():
        assert GameRound.query.one().answer in ("moon", "comet")


def test_kill_switch_ends_without_xp(env, monkeypatch):
    start(env, "number")
    say(env, 7, "50")
    monkeypatch.setenv("GAMES_ENABLED", "0")
    with env.app.app_context():
        before = xp_of(env, 7)
    assert say(env, 8, "51") is None
    finish(env)
    with env.app.app_context():
        assert xp_of(env, 7) == before and GameRound.query.one().status == "ended"
    assert env.api("post", "/games", kind="number", minutes=5, xp=10).status_code == 503
