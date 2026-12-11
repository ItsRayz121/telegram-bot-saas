"""Ban appeals (appeals.py) on both bot types: the private chat, the dashboard, the notice.

Run from the repo root:  python -m pytest backend/tests/test_appeals.py
"""
import asyncio
import os
import threading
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
from telegram.ext import ApplicationHandlerStop

from backend import appeals, group_ref, shared_bans
from backend.models import db, BanAppeal, Bot, Group, SharedBan, TelegramGroup, User, UserNotification
import backend.assistant.hub_models  # noqa: F401
from backend.routes.join_requests import join_requests_bp

CHAT, ON = "-5001", {"appeals": {"enabled": True}}


@pytest.fixture(params=["official", "custom"])
def env(request, monkeypatch):
    monkeypatch.delenv("BAN_APPEALS_ENABLED", raising=False)
    appeals._dms.clear()
    appeals._noticed.clear()
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", JWT_SECRET_KEY=os.environ["JWT_SECRET_KEY"],
                      SQLALCHEMY_ENGINE_OPTIONS={"poolclass": StaticPool, "connect_args": {"check_same_thread": False}},
                      JWT_TOKEN_LOCATION=["headers"], TESTING=True, SECRET_KEY="x")
    db.init_app(app)
    JWTManager(app)
    app.register_blueprint(join_requests_bp)
    e = NS(app=app, calls=[], refuse=None, status="kicked", said=[], data={})

    def call(token, method, timeout=15, **p):
        e.calls.append((method, p))
        return (False, e.refuse) if method == e.refuse else (True, {"username": "b"})
    monkeypatch.setattr(group_ref, "telegram_call", call)
    with app.app_context():
        db.create_all()
        owner, other = (User(email=f"{n}@x.io", full_name=n, auth_provider="email") for n in "ab")
        db.session.add_all([owner, other])
        db.session.flush()
        if request.param == "official":
            e.row = TelegramGroup(telegram_group_id=CHAT, title="Crypto", owner_user_id=owner.id, bot_status="active", settings=dict(ON))
            e.key, e.url = "official", f"/api/telegram-groups/{CHAT}/appeals"
            db.session.add(e.row)
        else:
            bot = Bot(user_id=owner.id, bot_username="my_bot", bot_token="x", is_active=True)
            bot.set_token("1:abc")
            db.session.add(bot)
            db.session.flush()
            e.row = Group(bot_id=bot.id, telegram_group_id=CHAT, group_name="Crypto", settings=dict(ON))
            db.session.add(e.row)
            db.session.flush()
            e.key, e.url = f"bot:{bot.id}", f"/api/bots/{bot.id}/groups/{e.row.id}/appeals"
        db.session.commit()
        e.owner = owner.id
        e.auth = {"Authorization": f"Bearer {create_access_token(str(owner.id))}"}
        e.stranger = {"Authorization": f"Bearer {create_access_token(str(other.id))}"}
        handlers = []
        appeals.register(NS(add_handler=lambda h, group=0: handlers.append(h)), app, e.key)
        e.start, e.button, e.text = (h.callback for h in handlers)
        user = NS(id=9, username="sam", full_name="Sam")

        async def member(chat_id, user_id):
            return NS(status=e.status)

        async def say(text, **kw):
            e.said.append(text)

        async def send(chat_id, text):
            e.said.append(text)

        async def answer(*a, **k):
            pass
        bot = NS(id=1, get_chat_member=member, send_message=send)

        def go(fn, text="", args=(), data=""):
            """Returns True when the update was taken (no other handler runs)."""
            upd = NS(effective_user=user, message=NS(text=text, reply_text=say),
                     callback_query=NS(data=data, from_user=user, answer=answer))
            try:
                asyncio.run(fn(upd, NS(bot=bot, args=list(args), user_data=e.data)))
            except ApplicationHandlerStop:
                return True
            return False
        e.go = go
        yield e


def _appeal(env, text="It was my brother, sorry"):
    assert env.go(env.start, args=[f"appeal_{CHAT}"]) is True
    return env.go(env.text, text=text)


def test_full_appeal_accepted(env):
    assert _appeal(env) is True
    assert "Why should the ban be lifted?" in env.said[0] and "was sent" in env.said[1]
    row = BanAppeal.query.one()
    assert (row.bot_key, row.name, row.status) == (env.key, "@sam", "open")
    note = UserNotification.query.one()
    assert note.user_id == env.owner and note.type == "ban_appeal" and "sub=Reports" in note.metadata_["url"]
    c = env.app.test_client()
    d = c.get(env.url, headers=env.auth).get_json()
    assert len(d["open"]) == 1 and d["link"].endswith(f"?start=appeal_{CHAT}")
    assert c.post(f"{env.url}/{row.id}", headers=env.auth, json={"decision": "accept", "reply": "Be nice"}).status_code == 200
    methods = [m for m, _ in env.calls]
    assert methods.index("unbanChatMember") < methods.index("sendMessage")
    assert "Be nice" in env.calls[-1][1]["text"] and env.calls[-1][1]["chat_id"] == 9
    assert c.post(f"{env.url}/{row.id}", headers=env.auth, json={"decision": "decline"}).status_code == 409


def test_accept_lifts_the_shared_ban_too(env, monkeypatch):
    monkeypatch.setattr(shared_bans, "_background", lambda fn, row_id: fn(row_id))
    env.row.settings = {**ON, "shared_bans": {"enabled": True}}
    db.session.add(SharedBan(owner_user_id=env.owner, telegram_user_id="9", applied_chats=[]))
    db.session.commit()
    _appeal(env)
    assert appeals.decide(group_ref.get(CHAT, env.key), BanAppeal.query.one().id, True, env.owner) is None
    assert SharedBan.query.one().lifted_at is not None


def test_refused_unban_keeps_the_appeal_open(env):
    _appeal(env)
    env.refuse = "unbanChatMember"
    r = env.app.test_client().post(f"{env.url}/{BanAppeal.query.one().id}", headers=env.auth, json={"decision": "accept"})
    assert r.status_code == 409 and "refused" in r.get_json()["error"]
    db.session.expire_all()
    assert BanAppeal.query.one().status == "open"


def test_decline_then_wait(env):
    _appeal(env)
    appeals.decide(group_ref.get(CHAT, env.key), BanAppeal.query.one().id, False, env.owner, "No")
    assert "unbanChatMember" not in [m for m, _ in env.calls]
    env.go(env.start, args=[f"appeal_{CHAT}"])
    assert "declined" in env.said[-1] and appeals.WAITING not in env.data
    BanAppeal.query.one().decided_at = datetime.utcnow() - timedelta(days=31)
    db.session.commit()
    _appeal(env)
    assert BanAppeal.query.count() == 2


def test_not_banned_off_or_unknown_group(env, monkeypatch):
    env.status = "member"
    env.go(env.start, args=[f"appeal_{CHAT}"])
    assert "aren't banned" in env.said[-1]
    env.status = "kicked"
    for arg in ("appeal_-999", "appeal_", "appeal_x;drop"):
        env.go(env.start, args=[arg])
        assert "doesn't take" in env.said[-1]
    monkeypatch.setenv("BAN_APPEALS_ENABLED", "0")
    env.go(env.start, args=[f"appeal_{CHAT}"])
    assert "doesn't take" in env.said[-1] and BanAppeal.query.count() == 0


def test_other_private_messages_pass_through(env):
    assert env.go(env.text, text="a normal message to the bot") is False
    assert env.go(env.start) is False and env.go(env.start, args=["login_x"]) is False
    env.go(env.start, args=[f"appeal_{CHAT}"])
    env.data[appeals.WAITING]["until"] = 0
    assert env.go(env.text, text="much later, about something else") is False
    env.go(env.start, args=[f"appeal_{CHAT}"])
    env.go(env.start)                                      # /start again leaves the appeal
    assert env.go(env.text, text="about something else") is False
    assert BanAppeal.query.count() == 0


def test_second_appeal_while_one_is_open(env):
    _appeal(env)
    env.go(env.button, data=f"ap:{CHAT}")
    assert "was sent" in env.said[-1] and BanAppeal.query.count() == 1


def _notices(env):
    for t in threading.enumerate():
        if t is not threading.current_thread() and getattr(t, "_target", None) is group_ref.telegram_call:
            t.join()
    return [p for m, p in env.calls if m == "sendMessage"]


def test_ban_notice_works_without_shared_bans_and_hides_the_admin(env):
    shared_bans.on_ban(env.key, CHAT, 9, "@sam", "Scam links")
    shared_bans.on_ban(env.key, CHAT, 9, "@sam", "Scam links")      # same ban reported twice
    shared_bans.on_ban(env.key, CHAT, 10, "x", "Banned by Alice")
    sent = _notices(env)
    assert len(sent) == 2 and "Scam links" in sent[0]["text"] and "Alice" not in sent[1]["text"]
    assert sent[0]["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == f"ap:{CHAT}"
    assert SharedBan.query.count() == 0


def test_no_notice_when_off_and_never_more_than_the_cap(env):
    env.row.settings = {"appeals": {"enabled": True, "dm_on_ban": False}}
    db.session.commit()
    shared_bans.on_ban(env.key, CHAT, 9)
    env.row.settings = dict(ON)
    db.session.commit()
    for uid in range(100, 130):
        shared_bans.on_ban(env.key, CHAT, uid)
    assert len(_notices(env)) == appeals.DM_PER_MINUTE


def test_only_the_groups_admins(env):
    _appeal(env)
    c, aid = env.app.test_client(), BanAppeal.query.one().id
    assert c.get(env.url, headers=env.stranger).status_code == 404
    assert c.post(f"{env.url}/{aid}", headers=env.stranger, json={"decision": "accept"}).status_code == 404
    assert c.post(f"{env.url}/{aid}", headers=env.auth, json={}).status_code == 400


def test_odd_settings_are_tolerated():
    for raw in (None, [], "x", {"wait_days": "abc"}, {"wait_days": -4}):
        assert 0 <= appeals.config({"appeals": raw})["wait_days"] <= 365
