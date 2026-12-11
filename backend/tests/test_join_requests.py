"""Join-request screening (join_requests.py) on the official bot and custom bots.

Run from the repo root:  python -m pytest backend/tests/test_join_requests.py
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

from backend import group_ref, join_requests as jr, shared_bans
from backend.models import db, AuditLog, Bot, BotEvent, Group, JoinRequest, TelegramGroup, User
import backend.assistant.hub_models  # noqa: F401
from backend.routes.join_requests import join_requests_bp

CHAT, CUSTOM = "-2001", "-2002"


class FakeBot:
    def __init__(self):
        self.calls, self.dm_ok = [], True

    async def send_message(self, chat_id, text, reply_markup=None):
        if not self.dm_ok:
            raise RuntimeError("Forbidden: bot can't initiate conversation")
        self.calls.append(("dm", chat_id, text, reply_markup))

    async def approve_chat_join_request(self, chat_id, user_id):
        self.calls.append(("approve", str(chat_id), user_id))

    async def decline_chat_join_request(self, chat_id, user_id):
        self.calls.append(("decline", str(chat_id), user_id))

    def did(self, what):
        return [c[1:] for c in self.calls if c[0] == what]

    @property
    def buttons(self):
        return [b for row in self.did("dm")[-1][2].inline_keyboard for b in row]


@pytest.fixture(params=["official", "custom"])
def env(request, monkeypatch):
    monkeypatch.delenv("JOIN_REQUESTS_ENABLED", raising=False)
    jr._sent.clear()
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", JWT_SECRET_KEY=os.environ["JWT_SECRET_KEY"],
                      JWT_TOKEN_LOCATION=["headers"], TESTING=True, SECRET_KEY="x")
    db.init_app(app)
    JWTManager(app)
    app.register_blueprint(join_requests_bp)
    with app.app_context():
        db.create_all()
        owner = User(email="o@x.io", full_name="O", auth_provider="email")
        db.session.add(owner)
        db.session.flush()
        tg = TelegramGroup(telegram_group_id=CHAT, title="Hub", owner_user_id=owner.id, bot_status="active", settings={})
        bot = Bot(user_id=owner.id, bot_username="b", bot_token="x", is_active=True)
        bot.set_token("1:abc")
        db.session.add_all([tg, bot])
        db.session.flush()
        grp = Group(bot_id=bot.id, telegram_group_id=CUSTOM, group_name="Hub", settings={})
        db.session.add(grp)
        db.session.commit()
        official = request.param == "official"
        row, key, chat = (tg, "official", CHAT) if official else (grp, f"bot:{bot.id}", CUSTOM)

        def settings(**kw):
            row.settings = {"join_requests": {"enabled": True, **kw}, "shared_bans": {"enabled": True}}
            db.session.commit()
        settings()
        fb = FakeBot()

        def ask(uid=50, username="sam"):
            user = NS(id=uid, username=username, first_name="Sam")
            asyncio.run(jr.on_request(app, fb, key, NS(chat=NS(id=int(chat)), from_user=user, user_chat_id=uid)))
            db.session.expire_all()

        def press(data, uid=50):
            said = []

            async def answer(text=None, show_alert=False):
                said.append(text)

            async def edit(text):
                said.append(text)
            q = NS(data=data, from_user=NS(id=uid), answer=answer, edit_message_text=edit)
            asyncio.run(jr.on_answer(app, fb, q))
            db.session.expire_all()
            return [s for s in said if s]

        base = f"/api/telegram-groups/{CHAT}" if official else f"/api/bots/{bot.id}/groups/{grp.id}"
        events = (lambda: [e.event_type for e in BotEvent.query.all()]) if official else \
                 (lambda: [e.action_type for e in AuditLog.query.all()])
        yield NS(app=app, bot=fb, key=key, chat=chat, settings=settings, ask=ask, press=press, owner=owner,
                 base=base, events=events, row=lambda: JoinRequest.query.one())


def test_button_lets_them_in_and_skips_a_second_verification(env):
    env.ask()
    assert "Hub" in env.bot.did("dm")[0][1] and env.bot.did("approve") == []
    assert not jr.passed_screening(env.app, env.key, env.chat, 50)
    said = env.press(env.bot.buttons[0].callback_data)
    assert env.bot.did("approve") == [(env.chat, 50)] and "You're in" in said[-1]
    assert jr.passed_screening(env.app, env.key, env.chat, 50)
    assert env.events() == ["join_request_approved"]
    # Pressing again does nothing.
    env.press(env.bot.buttons[0].callback_data)
    assert len(env.bot.did("approve")) == 1


def test_math_two_wrong_answers_decline(env):
    env.settings(method="math")
    env.ask()
    right = env.row().answer
    assert len(env.bot.buttons) == 4 and len({b.text for b in env.bot.buttons}) == 4
    wrong = next(b for b in env.bot.buttons if b.text != right).callback_data
    assert "one more try" in env.press(wrong)[0].lower()
    assert env.bot.did("decline") == []
    env.press(wrong)
    assert env.bot.did("decline") == [(env.chat, 50)] and env.row().status == jr.DECLINED


def test_math_right_answer_after_one_mistake(env):
    env.settings(method="math")
    env.ask()
    right = env.row().answer
    env.press(next(b for b in env.bot.buttons if b.text != right).callback_data)
    env.press(next(b for b in env.bot.buttons if b.text == right).callback_data)
    assert env.bot.did("approve") == [(env.chat, 50)]


def test_wrong_answers_can_leave_it_to_an_admin(env):
    env.settings(method="math", on_fail="leave")
    env.ask()
    wrong = next(b for b in env.bot.buttons if b.text != env.row().answer).callback_data
    env.press(wrong), env.press(wrong)
    assert env.bot.did("decline") == [] and env.row().status == jr.LEFT


def test_someone_else_cannot_answer(env):
    env.ask()
    env.press(env.bot.buttons[0].callback_data, uid=51)
    assert env.bot.did("approve") == []


def test_refused_without_a_question(env):
    env.settings(require_username=True)
    env.ask(60, username=None)
    assert env.bot.did("decline") == [(env.chat, 60)] and "username" in env.bot.did("dm")[0][1]
    shared_bans.add(env.owner.id, 61, "bad", run=lambda *a: None)
    env.ask(61)
    assert (env.chat, 61) in env.bot.did("decline") and len(env.bot.did("dm")) == 1


def test_checks_only_mode_approves_at_once(env):
    env.settings(method="none")
    env.ask()
    assert env.bot.did("approve") == [(env.chat, 50)] and env.bot.did("dm") == []


def test_request_waits_for_an_admin_when_the_dm_fails_or_there_is_a_flood(env, monkeypatch):
    env.bot.dm_ok = False
    env.ask()
    assert env.row().status == jr.LEFT and env.events() == ["join_request_waiting"]
    env.bot.dm_ok = True
    monkeypatch.setattr(jr, "DM_PER_MINUTE", 0)
    env.ask()
    assert env.bot.calls == []


def test_nobody_is_let_in_during_a_raid_lockdown(env):
    from backend.bot_features import raid_guard
    raid_guard.activate(env.chat, 5)
    try:
        env.settings(method="none")
        env.ask()
    finally:
        raid_guard.deactivate(env.chat)
    assert env.bot.calls == [] and env.row().status == jr.LEFT


def test_off_or_killed_does_nothing(env, monkeypatch):
    env.settings(enabled=False)
    env.ask()
    env.settings()
    monkeypatch.setenv("JOIN_REQUESTS_ENABLED", "0")
    env.ask()
    assert env.bot.calls == [] and JoinRequest.query.count() == 0


def test_timeout_declines_once_and_failures_are_capped(env, monkeypatch):
    calls = []
    result = [(False, "Timed out")]
    monkeypatch.setattr(group_ref, "telegram_call", lambda tok, m, **p: (calls.append((m, p["user_id"])), result[0])[1])
    env.ask()
    t = datetime.utcnow()
    assert jr.sweep(t) == {"declined": 0, "left": 0} and calls == []       # still has time
    for i in range(1, 8):
        jr.sweep(t + timedelta(minutes=10 * i))
    assert len(calls) == jr.SWEEP_ATTEMPTS and env.row().status == jr.LEFT
    result[0] = (True, True)
    env.ask()                                                              # asks again: starts over
    assert jr.sweep(t + timedelta(minutes=30))["declined"] == 1
    assert env.row().status == jr.DECLINED
    assert env.press(f"jr:{env.row().id}:ok") == ["This check has ended. Ask to join again."]


def test_timeout_with_leave_never_calls_telegram(env, monkeypatch):
    monkeypatch.setattr(group_ref, "telegram_call", lambda *a, **k: pytest.fail("called"))
    env.settings(on_fail="leave")
    env.ask()
    assert jr.sweep(datetime.utcnow() + timedelta(hours=1)) == {"declined": 0, "left": 1}


def test_bad_settings_fall_back():
    c = jr.config({"join_requests": {"enabled": 1, "method": "x", "timeout_minutes": "abc", "on_fail": 3}})
    assert (c["method"], c["timeout_minutes"], c["on_fail"]) == ("button", 5, "decline")
    assert jr.config({"join_requests": {"timeout_minutes": 99999}})["timeout_minutes"] == 1440
    assert not jr.config({"join_requests": "on"})["enabled"]


def test_dashboard_status_and_link(env, monkeypatch):
    replies = {"getChat": (True, {"join_by_request": False}), "getMe": (True, {"id": 9}),
               "getChatMember": (True, {"status": "administrator", "can_invite_users": True}),
               "createChatInviteLink": (True, {"invite_link": "https://t.me/+abc"})}
    monkeypatch.setattr("backend.group_ref.telegram_call", lambda tok, m, **p: replies[m])
    monkeypatch.setattr("backend.routes.join_requests.telegram_call", lambda tok, m, **p: replies[m])
    env.ask()
    h = {"Authorization": f"Bearer {create_access_token(identity=str(env.owner.id))}"}
    c = env.app.test_client()
    body = c.get(env.base + "/join-requests/status", headers=h).json
    assert body["approval_on"] is False and body["can_invite"] is True and body["open"] == 1
    assert c.post(env.base + "/join-requests/link", headers=h).json["link"] == "https://t.me/+abc"
    assert c.get(env.base + "/join-requests/status").status_code == 401
