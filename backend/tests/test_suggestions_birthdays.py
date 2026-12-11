"""Suggestions and birthdays (suggestions.py, birthdays.py) on both bot types.

Run from the repo root:  python -m pytest backend/tests/test_suggestions_birthdays.py
"""
import asyncio
import os
from datetime import date, datetime
from types import SimpleNamespace as NS

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-with-enough-length-1234")
os.environ.setdefault("ENCRYPTION_KEY", "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmE=")
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token
from sqlalchemy.pool import StaticPool

from backend import birthdays, group_ref, suggestions
from backend.models import db, Birthday, Bot, Group, Suggestion, TelegramGroup, User, UserNotification
import backend.assistant.hub_models  # noqa: F401
from backend.routes.join_requests import join_requests_bp

CHAT = "-5001"
IDEA = "A weekly quiz night on Fridays"


@pytest.fixture(params=["official", "custom"])
def env(request, monkeypatch):
    for k in ("SUGGESTIONS_ENABLED", "BIRTHDAYS_ENABLED"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr("backend.middleware.rate_limit._get_redis", lambda: None)
    monkeypatch.setattr("backend.middleware.rate_limit._fallback_check", lambda *a: True)
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", JWT_SECRET_KEY=os.environ["JWT_SECRET_KEY"],
                      SQLALCHEMY_ENGINE_OPTIONS={"poolclass": StaticPool, "connect_args": {"check_same_thread": False}},
                      JWT_TOKEN_LOCATION=["headers"], TESTING=True, SECRET_KEY="x")
    db.init_app(app)
    JWTManager(app)
    app.register_blueprint(join_requests_bp)
    e = NS(sent=[], edits=[], refuse=None, left=set(), redrawn=[], replies=[], deleted=[])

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
        start = {"welcome": {"enabled": True}}
        if request.param == "official":
            e.row = TelegramGroup(telegram_group_id=CHAT, title="Crypto", owner_user_id=owner.id, bot_status="active",
                                  settings=start, timezone="Asia/Karachi")
            e.key, e.base = "official", f"/api/telegram-groups/{CHAT}"
        else:
            bot = Bot(user_id=owner.id, bot_username="my_bot", bot_token="x", is_active=True)
            bot.set_token("1:abc")
            db.session.add(bot)
            db.session.flush()
            e.row = Group(bot_id=bot.id, telegram_group_id=CHAT, group_name="Crypto", settings=start, timezone="Asia/Karachi")
            e.key = f"bot:{bot.id}"
        db.session.add(e.row)
        db.session.commit()
        if request.param == "custom":
            e.base = f"/api/bots/{bot.id}/groups/{e.row.id}"
        auth = {"Authorization": f"Bearer {create_access_token(str(owner.id))}"}
        e.stranger = {"Authorization": f"Bearer {create_access_token(str(other.id))}"}
        e.client = client = app.test_client()
        e.api = lambda method, path, **body: getattr(client, method)(e.base + path, headers=auth, json=body or None)
        handlers = []
        for mod in (suggestions, birthdays):
            mod.register(NS(add_handler=handlers.append), app, e.key)
        e.suggest, e.press, e.birthday = (h.callback for h in handlers)

        async def reply(text, **kw):
            e.replies.append(text)

        async def delete():
            e.deleted.append(1)

        async def edit(**kw):
            e.redrawn.append(kw["reply_markup"])
        e.bot = NS(id=1, edit_message_reply_markup=edit)

        def say(fn, text, uid=9, username="sam"):
            upd = NS(message=NS(text=text, message_thread_id=None, reply_text=reply, delete=delete),
                     effective_user=NS(id=uid, username=username, full_name="Sam <S>"), effective_chat=NS(id=int(CHAT)))
            asyncio.run(fn(upd, NS(bot=e.bot)))
        e.say = say
        e.ref = lambda: group_ref.get(CHAT, e.key)
        yield e
        db.session.remove()


# ── Suggestions ──────────────────────────────────────────────────────────────

def test_suggest_vote_and_answer(env, monkeypatch):
    env.say(env.suggest, f"/suggest {IDEA}")
    assert env.sent == [] and env.replies == []                         # off by default: silent
    assert env.api("put", "/suggestions", enabled=True, topic_id="7").status_code == 200
    assert env.ref().settings["welcome"] == {"enabled": True}           # other sections untouched
    env.say(env.suggest, f"/suggest@my_bot {IDEA} <b>")
    msg = env.sent[0]
    assert "@sam" in msg["text"] and "&lt;b&gt;" in msg["text"] and msg["message_thread_id"] == 7 and env.deleted == [1]
    sid = Suggestion.query.one().id
    answers = []

    async def votes():
        async def answer(text):
            answers.append(text)
        for uid, value in ((1, 1), (2, 1), (3, -1), (3, 1), (1, 1)):
            q = NS(data=f"sg:{sid}:{value}", from_user=NS(id=uid), message=NS(chat=NS(id=int(CHAT)), message_id=901), answer=answer)
            await env.press(NS(callback_query=q), NS(bot=env.bot))
        await asyncio.gather(*(t for t in asyncio.all_tasks() if t is not asyncio.current_task()))
    asyncio.run(votes())
    assert answers == ["Vote counted."] * 3 + ["Vote changed.", "Vote removed."]
    assert len(env.redrawn) == 1                                        # five votes, one edit
    assert [b["text"] for b in env.redrawn[0]["inline_keyboard"][0]] == ["👍 2", "👎 0"]
    d = env.api("get", "/suggestions").get_json()
    assert d["settings"] == {"enabled": True, "topic_id": 7} and d["suggestions"][0]["up"] == 2
    assert env.api("post", f"/suggestions/{sid}", decision="approve", reply="Starts in May").status_code == 200
    assert "Approved" in env.edits[0]["text"] and "Starts in May" in env.edits[0]["text"] and env.edits[0]["reply_markup"] == {"inline_keyboard": []}
    assert env.api("post", f"/suggestions/{sid}", decision="decline").status_code == 409
    assert suggestions.vote(sid, CHAT, 5, 1) == ("Voting on this is closed.", False)


@pytest.mark.parametrize("text", ["short", "join now https://x.y", "see t.me/scam for more", "go to free-coins.xyz today", "x" * 1001])
def test_bad_suggestions_are_refused(env, text):
    env.api("put", "/suggestions", enabled=True)
    env.say(env.suggest, f"/suggest {text}")
    assert env.sent == [] and len(env.replies) == 1 and Suggestion.query.count() == 0


def test_daily_cap_failed_post_and_switches(env, monkeypatch):
    env.api("put", "/suggestions", enabled=True)
    env.refuse = "Forbidden"
    env.say(env.suggest, f"/suggest {IDEA}")
    assert Suggestion.query.count() == 0 and "couldn't post" in env.replies[-1]
    env.refuse = None
    for _ in range(6):
        env.say(env.suggest, f"/suggest {IDEA}")
    assert Suggestion.query.count() == 5 and "5 suggestions a day" in env.replies[-1]
    assert env.client.get(env.base + "/suggestions", headers=env.stranger).status_code == 404
    monkeypatch.setenv("SUGGESTIONS_ENABLED", "0")
    env.say(env.suggest, f"/suggest {IDEA}", uid=10)
    assert Suggestion.query.count() == 5


def test_whole_settings_save_cannot_undo_them():
    from backend.routes.settings import clean_settings_payload
    assert clean_settings_payload({"suggestions": {"enabled": False}, "birthdays": {}, "welcome": {}}, {}) == ({"welcome": {}}, set())


# ── Birthdays ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text,want", [("14 March", (14, 3)), ("march 14", (14, 3)), ("14 mar", (14, 3)), ("14.03", (14, 3)), ("14/3", (14, 3)),
                                       ("29 feb", (29, 2)), ("30 feb", None), ("31.04", None), ("14.13", None), ("hello", None),
                                       ("14", None), ("march", None), ("14 March 1990", None), ("0 may", None)])
def test_dates(text, want):
    assert birthdays.parse(text) == want


def test_leap_day_and_days_left():
    assert birthdays.is_today(29, 2, date(2027, 2, 28)) and not birthdays.is_today(29, 2, date(2028, 2, 28))
    assert birthdays.is_today(29, 2, date(2028, 2, 29)) and birthdays.days_until(1, 1, date(2026, 12, 31)) == 1


def test_save_show_and_remove(env):
    env.say(env.birthday, "/birthday 14 March")
    assert env.replies == []                                            # off by default
    env.api("put", "/birthdays", enabled=True, hour=9, message="")
    for text, start in (("", "Send your day"), ("x", "I couldn't read"), ("14 March", "Saved: 14 March"), ("", "Your birthday here is 14 March"),
                        ("off", "Your birthday was removed"), ("off", "You haven't saved")):
        env.say(env.birthday, f"/birthday {text}")
        assert env.replies[-1].startswith(start), text


def test_saving_it_on_the_day_is_not_a_free_greeting(env):
    env.api("put", "/birthdays", enabled=True, hour=0, message="")
    today = birthdays.local_now("Asia/Karachi", datetime.utcnow())
    for text in (f"{today.day}.{today.month}", "off", f"{today.day}.{today.month}"):
        env.say(env.birthday, f"/birthday {text}")
    assert "from next year" in env.replies[-1] and birthdays.run_due() == 0 and env.sent == []


def test_greets_once_in_the_groups_own_day(env):
    env.api("put", "/birthdays", enabled=True, hour=9, message="", topic_id=4)
    for uid, name, text in ((1, "sam", "14 March"), (2, None, "14 March"), (3, "gone", "14 March"), (4, "later", "15 March")):
        env.say(env.birthday, f"/birthday {text}", uid=uid, username=name)
    env.left = {3}
    assert birthdays.run_due(datetime(2027, 3, 14, 3, 30)) == 0         # 08:30 in Karachi
    assert birthdays.run_due(datetime(2027, 3, 14, 4, 5)) == 2
    text = env.sent[0]["text"]
    assert "@sam" in text and 'tg://user?id=2">Sam &lt;S&gt;' in text and "gone" not in text and env.sent[0]["message_thread_id"] == 4
    assert birthdays.run_due(datetime(2027, 3, 14, 12, 0)) == 0 and len(env.sent) == 1
    env.say(env.birthday, "/birthday 15 March", uid=1)                  # moving the date earns no second greeting
    assert birthdays.run_due(datetime(2027, 3, 15, 4, 5)) == 1 and "@later" in env.sent[1]["text"]
    assert birthdays.run_due(datetime(2028, 3, 14, 4, 5)) == 1


def test_failed_greeting_stops_after_four_tries(env):
    env.api("put", "/birthdays", enabled=True, hour=0, message="Hi {names}")
    env.say(env.birthday, "/birthday 14 March")
    env.refuse = "Internal Server Error"
    for minute in range(0, 60, 10):
        assert birthdays.run_due(datetime(2027, 3, 14, 5, minute)) == 0
    b = Birthday.query.one()
    assert b.greeted_year == 2027 and b.tries == 0 and UserNotification.query.count() == 1


def test_birthday_dashboard_and_kill_switch(env, monkeypatch):
    env.api("put", "/birthdays", enabled=True, hour=99, message="x" * 900)
    env.say(env.birthday, "/birthday 14 March")
    d = env.api("get", "/birthdays").get_json()
    assert d["total"] == 1 and d["upcoming"][0]["date"] == "14 March" and d["settings"]["hour"] == 23 and len(d["settings"]["message"]) == 500
    monkeypatch.setenv("BIRTHDAYS_ENABLED", "0")
    assert birthdays.run_due(datetime(2027, 3, 14, 20, 0)) == 0


def test_both_bots_and_the_scheduler_are_wired():
    root = os.path.join(os.path.dirname(__file__), "..")
    for name, needle in (("official_bot.py", "birthdays.register(a, flask_app"), ("bot_manager.py", "birthdays.register(app, self.app_context"),
                         ("official_bot.py", "suggestions.register(a, flask_app"), ("bot_manager.py", "suggestions.register(app, self.app_context"),
                         ("app.py", 'label="_run_birthdays"')):
        assert needle in open(os.path.join(root, name), encoding="utf-8").read(), needle
