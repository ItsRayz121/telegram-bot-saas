"""Support tickets (tickets.py) on both bot types: member messages, admin replies, closing, the contact button."""
import base64
import os
from types import SimpleNamespace as NS

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-" + "j" * 40)                       # throwaway, built at runtime
os.environ.setdefault("ENCRYPTION_KEY", base64.urlsafe_b64encode(b"t" * 32).decode())
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token
from sqlalchemy.pool import StaticPool

from backend import group_ref, retry_policy, tickets
from backend.models import db, Bot, Group, TelegramGroup, Ticket, TicketMessage, User
import backend.assistant.hub_models  # noqa: F401
from backend.routes.tickets import tickets_bp

CHAT = "-5003"


@pytest.fixture(params=["official", "custom"])
def env(request, monkeypatch):
    monkeypatch.delenv("TICKETS_ENABLED", raising=False)
    e_notes = []
    monkeypatch.setattr(retry_policy, "notify_owner", lambda *a, **k: e_notes.append(a))
    monkeypatch.setattr("backend.middleware.rate_limit._get_redis", lambda: None)
    monkeypatch.setattr("backend.middleware.rate_limit._fallback_check", lambda *a: True)
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", JWT_SECRET_KEY=os.environ["JWT_SECRET_KEY"],
                      SQLALCHEMY_ENGINE_OPTIONS={"poolclass": StaticPool, "connect_args": {"check_same_thread": False}},
                      JWT_TOKEN_LOCATION=["headers"], TESTING=True, SECRET_KEY="x")
    db.init_app(app)
    JWTManager(app)
    app.register_blueprint(tickets_bp)
    e = NS(notes=e_notes, app=app, sent=[], edits=[], deleted=[], refuse=None, kind=request.param)

    def call(token, method, timeout=15, **p):
        if method == "editMessageText":
            e.edits.append(p)
            return True, True
        if method == "getMe":
            return True, {"username": "my_bot"}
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
                                         bot_status="active", settings={"tickets": {"enabled": True}}))
            e.url, e.bot_key = f"/api/telegram-groups/{CHAT}/tickets", "official"
        else:
            bot = Bot(user_id=owner.id, bot_username="my_bot", bot_token="x", is_active=True)
            bot.set_token("1:abc")
            db.session.add(bot)
            db.session.flush()
            g = Group(bot_id=bot.id, telegram_group_id=CHAT, group_name="Crypto", settings={"tickets": {"enabled": True}})
            db.session.add(g)
            db.session.flush()
            e.url, e.bot_key = f"/api/bots/{bot.id}/groups/{g.id}/tickets", f"bot:{bot.id}"
        db.session.commit()
        auth = {"Authorization": f"Bearer {create_access_token(str(owner.id))}"}
        e.stranger = {"Authorization": f"Bearer {create_access_token(str(other.id))}"}
        e.client = client = app.test_client()
        e.api = lambda method, path="", **body: getattr(client, method)(e.url + path, headers=auth, json=body or None)
        e.ref = lambda: group_ref.get(CHAT, e.bot_key)
        yield e
        db.session.remove()


def member_writes(e, text, uid=7, name="@ann"):
    with e.app.app_context():
        return tickets.add_member_message(e.ref(), uid, name, text)


def test_member_message_opens_one_ticket_and_tells_the_owner(env):
    assert member_writes(env, "Hello, my deposit is missing").startswith("Sent.")
    assert member_writes(env, "Any news?").startswith("Added to your conversation")
    with env.app.app_context():
        t = Ticket.query.one()
        assert (t.status, t.unread, t.subject) == ("open", True, "Hello, my deposit is missing")
        assert TicketMessage.query.filter_by(ticket_id=t.id).count() == 2
    assert len(env.notes) == 1                                  # only the first message
    data = env.api("get").get_json()
    assert data["unread"] == 1 and data["open"][0]["name"] == "@ann"
    assert env.client.get(env.url, headers=env.stranger).status_code == 404


def test_off_and_kill_switch(env, monkeypatch):
    env.api("put", "/settings", enabled=False)
    assert "doesn't take messages" in member_writes(env, "hi there")
    env.api("put", "/settings", enabled=True, intro="Be brief.")
    monkeypatch.setenv("TICKETS_ENABLED", "0")
    assert "doesn't take messages" in member_writes(env, "hi there")
    with env.app.app_context():
        assert Ticket.query.count() == 0


def test_admin_reply_goes_privately_then_close_and_reopen(env):
    member_writes(env, "Help please")
    tid = env.api("get").get_json()["open"][0]["id"]
    th = env.api("get", f"/{tid}").get_json()
    assert th["ticket"]["unread"] is False and len(th["messages"]) == 1
    r = env.api("post", f"/{tid}/reply", text="We are on it.")
    assert r.status_code == 200 and r.get_json()["messages"][-1]["from_staff"] is True
    sent = env.sent[-1]
    assert sent["chat_id"] == 7 and "We are on it." in sent["text"]
    assert [b["callback_data"] for b in sent["reply_markup"]["inline_keyboard"][0]] == [f"tk:r:{tid}", f"tk:c:{tid}"]
    assert env.api("post", f"/{tid}/status", status="closed").status_code == 200
    assert env.api("post", f"/{tid}/reply", text="late").status_code == 409
    member_writes(env, "New question")                          # a new ticket, the old one stays closed
    assert env.api("post", f"/{tid}/status", status="open").status_code == 409


def test_reply_that_cannot_be_delivered_is_not_saved(env):
    member_writes(env, "Help please")
    tid = env.api("get").get_json()["open"][0]["id"]
    env.refuse = "Forbidden: bot was blocked by the user"
    r = env.api("post", f"/{tid}/reply", text="Hello?")
    assert r.status_code == 502
    with env.app.app_context():
        assert TicketMessage.query.filter_by(from_staff=True).count() == 0


def test_member_closes_own_ticket_only(env):
    member_writes(env, "Help please")
    with env.app.app_context():
        t = Ticket.query.one()
        assert "already closed" in tickets.close_by_member(env.ref(), t.id, 999)
        assert tickets.close_by_member(env.ref(), t.id, 7).startswith("Closed")
        assert Ticket.query.one().status == "closed"


def test_contact_button_post(env):
    r = env.api("post", "/button", topic_id=None)
    assert r.status_code == 201
    button = env.sent[-1]["reply_markup"]["inline_keyboard"][0][0]
    assert button["url"].endswith(f"?start=tk_{CHAT}")
