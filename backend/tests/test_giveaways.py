"""Giveaways (giveaways.py) on both bot types: start, enter, draw, announce, reroll.

Run from the repo root:  python -m pytest backend/tests/test_giveaways.py
"""
import asyncio
import os
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-with-enough-length-1234")
os.environ.setdefault("ENCRYPTION_KEY", "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmE=")
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token
from sqlalchemy.pool import StaticPool

from backend import giveaways, group_ref
from backend.models import db, Bot, Giveaway, Group, Member, OfficialMember, TelegramGroup, User, UserNotification
import backend.assistant.hub_models  # noqa: F401
from backend.routes.join_requests import join_requests_bp

CHAT = "-5001"


@pytest.fixture(params=["official", "custom"])
def env(request, monkeypatch):
    monkeypatch.delenv("GIVEAWAYS_ENABLED", raising=False)
    monkeypatch.setattr("backend.middleware.rate_limit._get_redis", lambda: None)
    monkeypatch.setattr("backend.middleware.rate_limit._fallback_check", lambda *a: True)
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", JWT_SECRET_KEY=os.environ["JWT_SECRET_KEY"],
                      SQLALCHEMY_ENGINE_OPTIONS={"poolclass": StaticPool, "connect_args": {"check_same_thread": False}},
                      JWT_TOKEN_LOCATION=["headers"], TESTING=True, SECRET_KEY="x")
    db.init_app(app)
    JWTManager(app)
    app.register_blueprint(join_requests_bp)
    e = NS(app=app, sent=[], edits=[], refuse=None, left=set())

    def call(token, method, timeout=15, **p):
        if method == "getChatMember":
            return True, {"status": "left" if p["user_id"] in e.left else "member"}
        if method == "editMessageText":
            e.edits.append(p)
            return True, True
        if e.refuse:
            return False, e.refuse
        e.sent.append(p)
        return True, {"message_id": 900 + len(e.sent)}
    monkeypatch.setattr(group_ref, "telegram_call", call)
    with app.app_context():
        db.create_all()
        owner, other = (User(email=f"{n}@x.io", full_name=n, auth_provider="email") for n in "ab")
        db.session.add_all([owner, other])
        db.session.flush()
        if request.param == "official":
            db.session.add(TelegramGroup(telegram_group_id=CHAT, title="Crypto", owner_user_id=owner.id, bot_status="active", settings={}))
            db.session.flush()
            db.session.add(OfficialMember(telegram_group_id=CHAT, telegram_user_id="5", level=5))
            e.url = f"/api/telegram-groups/{CHAT}/giveaways"
        else:
            bot = Bot(user_id=owner.id, bot_username="my_bot", bot_token="x", is_active=True)
            bot.set_token("1:abc")
            db.session.add(bot)
            db.session.flush()
            g = Group(bot_id=bot.id, telegram_group_id=CHAT, group_name="Crypto", settings={})
            db.session.add(g)
            db.session.flush()
            db.session.add(Member(group_id=g.id, telegram_user_id="5", level=5))
            e.url = f"/api/bots/{bot.id}/groups/{g.id}/giveaways"
        db.session.commit()
        auth = {"Authorization": f"Bearer {create_access_token(str(owner.id))}"}
        e.stranger = {"Authorization": f"Bearer {create_access_token(str(other.id))}"}
        e.client = client = app.test_client()
        e.api = lambda method, path="", **body: getattr(client, method)(e.url + path, headers=auth, json=body or None)
        yield e
        db.session.remove()


def _start(e, **kw):
    r = e.api("post", **{"prize": "10 <b>USDT", "minutes": 60, "winner_count": 2, **kw})
    assert r.status_code == 201, r.get_json()
    return r.get_json()["giveaway"]["id"]


def _enter(gid, *users, chat=CHAT):
    return [giveaways.enter(gid, chat, u, f"@u{u}" if u % 2 else f"User <{u}>") for u in users]


LATER = datetime.utcnow() + timedelta(hours=2)


def test_the_whole_thing(env):
    gid = _start(env, topic_id="7")
    msg = env.sent[0]
    assert "10 &lt;b&gt;USDT" in msg["text"] and msg["message_thread_id"] == 7
    assert msg["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == f"gw:{gid}"
    assert all(t.startswith("You're in!") for t in _enter(gid, 1, 2, 3, 4))
    assert _enter(gid, 1) == ["You're already in. Good luck!"]
    assert giveaways.run_due() == {"drawn": 0, "announced": 0, "refreshed": 1}
    assert "Entries: 4" in env.edits[-1]["text"] and giveaways.run_due()["refreshed"] == 0
    env.left = {1, 2}
    assert giveaways.run_due(LATER)["drawn"] == 1
    g = db.session.get(Giveaway, gid)
    assert g.status == "ended" and {w["id"] for w in g.winners} == {"3", "4"}       # people who left can't win
    assert "Congratulations" in env.sent[1]["text"] and "@u3" in env.sent[1]["text"] and "tg://user?id=4" in env.sent[1]["text"]
    assert env.sent[1]["reply_parameters"]["message_id"] == 901
    assert env.edits[-1]["reply_markup"] == {"inline_keyboard": []} and "Won by" in env.edits[-1]["text"]
    assert giveaways.run_due(LATER) == {"drawn": 0, "announced": 0, "refreshed": 0} and len(env.sent) == 2
    assert _enter(gid, 9) == ["This giveaway is over."]


def test_reroll(env):
    gid = _start(env, winner_count=1)
    _enter(gid, 1, 2)
    assert env.api("post", f"/{gid}/reroll", user_id="1").status_code == 409        # still running
    assert env.api("post", f"/{gid}/end").status_code == 200
    first = db.session.get(Giveaway, gid).winners[0]["id"]
    second = {"1": "2", "2": "1"}[first]
    assert env.api("post", f"/{gid}/reroll", user_id=first).status_code == 200
    assert db.session.get(Giveaway, gid).winners[0]["id"] == second and "New winner" in env.sent[-1]["text"]
    assert env.api("post", f"/{gid}/reroll", user_id=first).status_code == 409      # no longer a winner
    r = env.api("post", f"/{gid}/reroll", user_id=second)
    assert r.status_code == 409 and "Nobody else" in r.get_json()["error"]          # never the swapped-out person


def test_level_and_wrong_chat(env):
    gid = _start(env, min_level=3)
    assert _enter(gid, 5)[0].startswith("You're in!")
    assert _enter(gid, 6) == ["You need level 3 to enter. You're at level 1."]
    assert "doesn't exist" in _enter(gid, 5, chat="-9")[0]


def test_limit_cancel_and_input(env):
    gid = _start(env)
    r = env.api("post", prize="x", minutes=60)
    assert r.status_code == 403 and "1 running giveaway " in r.get_json()["error"]
    assert env.api("post", f"/{gid}/cancel").status_code == 200 and "cancelled" in env.edits[-1]["text"]
    assert env.api("post", f"/{gid}/cancel").status_code == 409 and env.api("post", f"/{gid}/end").status_code == 409
    for bad in ({"prize": ""}, {"minutes": 1}, {"minutes": "x"}, {"winner_count": 0}, {"winner_count": 21}, {"topic_id": "a"}):
        assert env.api("post", **{"prize": "x", "minutes": 60, **bad}).status_code == 400, bad
    env.refuse = "Bad Request: not enough rights to send text messages to the chat"
    assert env.api("post", prize="x", minutes=60).status_code == 502
    assert [g["status"] for g in env.api("get").get_json()["giveaways"]] == ["cancelled"]       # nothing left behind


def test_failed_announcement_is_retried_then_reported_once(env):
    gid = _start(env)
    _enter(gid, 1)
    env.refuse = "Internal Server Error"
    now = LATER
    giveaways.run_due(now)
    winners = db.session.get(Giveaway, gid).winners
    assert winners and db.session.get(Giveaway, gid).announce_at
    for _ in range(8):
        now += timedelta(hours=2)
        giveaways.run_due(now)
    g = db.session.get(Giveaway, gid)
    assert g.announce_tries == 5 and g.winners == winners and UserNotification.query.count() == 1


def test_nobody_entered(env):
    gid = _start(env)
    giveaways.run_due(LATER)
    assert db.session.get(Giveaway, gid).winners == [] and "no winner" in env.sent[-1]["text"]


def test_kill_switch_and_access(env, monkeypatch):
    gid = _start(env)
    assert env.client.get(env.url, headers=env.stranger).status_code == 404
    monkeypatch.setenv("GIVEAWAYS_ENABLED", "0")
    assert giveaways.run_due(LATER)["drawn"] == 0 and "paused" in _enter(gid, 1)[0]
    monkeypatch.delenv("GIVEAWAYS_ENABLED")
    assert giveaways.run_due(LATER)["drawn"] == 1


def test_the_button(env):
    gid = _start(env)
    handlers, answers = [], []
    giveaways.register(NS(add_handler=handlers.append), env.app)

    async def answer(text, show_alert=False):
        answers.append(text)
    user = NS(id=5, username=None, full_name="Five")
    query = NS(data=f"gw:{gid}", from_user=user, message=NS(chat=NS(id=int(CHAT))), answer=answer)
    asyncio.run(handlers[0].callback(NS(callback_query=query), None))
    assert answers[0].startswith("You're in!")


def test_both_bots_and_the_scheduler_are_wired():
    root = os.path.join(os.path.dirname(__file__), "..")
    for name, needle in (("official_bot.py", "giveaways.register(a, flask_app)"),
                         ("bot_manager.py", "giveaways.register(app, self.app_context)"), ("app.py", 'label="_run_giveaways"')):
        assert needle in open(os.path.join(root, name), encoding="utf-8").read(), name
