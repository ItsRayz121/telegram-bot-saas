"""Echo in private and public groups: nothing is lost, everyone who added it is served, setup never
fails silently.   python -m pytest backend/tests/test_echo_groups.py"""
import asyncio
import json
import os
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret")
os.environ.setdefault("ENCRYPTION_KEY", "test-encryption-key")
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
import redis
from flask import Flask
from telegram.error import Forbidden

from backend.assistant import ai_key_resolver, hub_consent, hub_digest, hub_extraction, hub_message_router as router
from backend.assistant.hub_crypto import _dec, _enc
from backend.assistant.hub_models import HubBotIdentity, HubConnectedGroup, HubMeeting, HubReminder
from backend.models import User, db

OLD, NEW = -100, -1009


class FakeRedis:
    def __init__(self): self.d = {}
    def pipeline(self): return self
    def execute(self): pass
    def expire(self, *a): pass
    def expireat(self, *a): pass
    def get(self, k): return self.d.get(k)
    def set(self, k, v, nx=False, ex=None):
        if nx and k in self.d: return None
        self.d[k] = v
        return True
    def delete(self, k): self.d.pop(k, None)
    def incr(self, k): self.d[k] = int(self.d.get(k, 0)) + 1; return self.d[k]
    def rpush(self, k, *v): self.d.setdefault(k, []).extend(v)
    def lpush(self, k, *v): self.d[k] = list(reversed(v)) + self.d.get(k, [])
    def llen(self, k): return len(self.d.get(k, []))
    def lrange(self, k, a, b): return self.d.get(k, [])[a:None if b == -1 else b + 1]
    def ltrim(self, k, a, b): self.d[k] = self.lrange(k, a, b)
    def sadd(self, k, v): self.d.setdefault(k, set()).add(v)
    def smembers(self, k): return set(self.d.get(k, set()))


@pytest.fixture
def env(monkeypatch):
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", TESTING=True, SECRET_KEY="x")
    db.init_app(app)
    r = FakeRedis()
    monkeypatch.setattr(redis, "from_url", lambda *a, **k: r)
    monkeypatch.setattr(hub_extraction, "_has_ai_key", lambda u: True)
    with app.app_context():
        db.create_all()
        yield app, r


def owner(n, bot_type="official", chat=OLD, tz="UTC"):
    u = User(email=f"u{n}@x.io", full_name=f"U{n}", auth_provider="email", telegram_user_id=str(n), timezone=tz)
    db.session.add(u); db.session.flush()
    b = HubBotIdentity(id=f"bot{n}", user_id=u.id, bot_type=bot_type, display_name="E", is_active=True)
    g = HubConnectedGroup(id=f"grp{n}", bot_id=b.id, user_id=u.id, telegram_group_id=chat, group_name="G",
                          is_active=True, consent_confirmed_at=datetime.utcnow())
    db.session.add_all([b, g]); db.session.commit()
    return u, b, g


def msg(text="call tomorrow 3pm", **k):
    return NS(text=text, caption=None, from_user=NS(full_name="Ann", id=5), **{"migrate_to_chat_id": None, **k})


def key(n): return f"assistant:buffer:bot{n}:grp{n}"


def test_everyone_who_added_echo_gets_the_message(env):
    app, r = env
    owner(1); owner(2); owner(3, bot_type="custom")
    router.buffer_hub_message(app, OLD, msg())
    assert [r.llen(key(n)) for n in (1, 2, 3)] == [1, 1, 0]
    router.buffer_hub_message(app, OLD, msg(), hub_bot_id="bot3")
    assert [r.llen(key(n)) for n in (1, 2, 3)] == [1, 1, 1]


def test_private_group_made_public_stays_connected(env):
    app, r = env
    _, _, g = owner(1)
    g.is_active, g.pause_reason = False, "bot_removed"
    db.session.commit()
    router.buffer_hub_message(app, OLD, msg(text=None, migrate_to_chat_id=NEW))
    router.buffer_hub_message(app, NEW, msg())
    assert r.llen(key(1)) == 1


def test_group_paused_by_its_owner_stays_paused_after_upgrade(env):
    app, r = env
    _, _, g = owner(1)
    g.is_active, g.pause_reason = False, "user_paused"
    db.session.commit()
    router.buffer_hub_message(app, OLD, msg(text=None, migrate_to_chat_id=NEW))
    router.buffer_hub_message(app, NEW, msg())
    assert r.llen(key(1)) == 0


def test_messages_wait_when_plan_has_no_ai_and_expire_after_72h(env, monkeypatch):
    app, r = env
    owner(1)
    def refuse(*a, **k): raise ai_key_resolver.QuotaExceededError("no AI")
    monkeypatch.setattr(ai_key_resolver, "resolve_ai_provider_for_group", refuse)
    r.rpush(key(1), json.dumps({"ts": (datetime.utcnow() - timedelta(hours=73)).isoformat(), "text": "old"}))
    router.buffer_hub_message(app, OLD, msg("new"))
    assert hub_extraction._run("bot1", "grp1")["status"] == "no_ai_allowance"
    assert [json.loads(x)["text"] for x in r.lrange(key(1), 0, -1)] == ["new"]


def test_failed_ai_call_keeps_messages_in_order_then_gives_up(env, monkeypatch):
    app, r = env
    owner(1)
    monkeypatch.setattr(ai_key_resolver, "resolve_ai_provider_for_group", lambda *a, **k: {"api_key": "k"})
    def boom(**k): raise RuntimeError("down")
    monkeypatch.setattr(hub_extraction, "_call_openai", boom)
    for t in ("a", "b", "c"):
        router.buffer_hub_message(app, OLD, msg(t))
    for _ in range(hub_extraction.MAX_AI_FAILURES - 1):
        hub_extraction._run("bot1", "grp1")
        assert [json.loads(x)["text"] for x in r.lrange(key(1), 0, -1)] == ["a", "b", "c"]
    hub_extraction._run("bot1", "grp1")
    assert r.llen(key(1)) == 0


def test_meeting_is_saved_once_in_the_owners_timezone(env, monkeypatch):
    app, r = env
    owner(1, tz="Asia/Karachi")[0].subscription_tier = "pro"
    db.session.commit()
    monkeypatch.setattr(ai_key_resolver, "resolve_ai_provider_for_group", lambda *a, **k: {"api_key": "k"})
    day = (datetime.utcnow() + timedelta(days=5)).strftime("%Y-%m-%d")
    found = {"meetings": [{"title": "Budget call", "scheduled_at": f"{day}T15:00:00"}]}
    monkeypatch.setattr(hub_extraction, "_call_openai",
                        lambda **k: (hub_extraction._validate_output(json.dumps(found)), 1, "m"))
    def say():
        router.buffer_hub_message(app, OLD, msg())
        assert hub_extraction._run("bot1", "grp1")["status"] == "complete"
    say(); say()
    m = HubMeeting.query.one()
    assert _dec(m.title) == "Budget call" and m.scheduled_at.hour == 10  # 15:00 in Karachi
    found["meetings"][0]["title"] = "Design review"
    say()
    assert HubMeeting.query.count() == 2


def test_reminder_is_escaped_and_retried_when_sending_fails(env, monkeypatch):
    app, _ = env
    u, b, g = owner(1)
    db.session.add(HubReminder(user_id=u.id, bot_id=b.id, content=_enc("ask user_name"), remind_at=datetime.utcnow()))
    db.session.commit()
    sent, ok = [], [False, True]
    monkeypatch.setattr("backend.assistant.hub_token.resolve_hub_send_token", lambda b: "t")
    monkeypatch.setattr("backend.telegram_safe.safe_send_message", lambda t, c, text, **k: sent.append(text) or ok.pop(0))
    assert [hub_digest._deliver_due_reminders() for _ in range(3)] == [0, 1, 0]
    assert "user\\_name" in sent[0]


class Bot:
    def __init__(self, blocked=False, reads_all=False, status="member"):
        self.sent, self.blocked, self.reads_all, self.status = [], blocked, reads_all, status
    async def get_chat_member_count(self, c): return 5
    async def get_chat(self, c): return NS(id=c, title="Team [x]_1", username=None)
    async def get_me(self): return NS(id=9, can_read_all_group_messages=self.reads_all)
    async def get_chat_member(self, c, u): return NS(status=self.status)
    async def send_message(self, chat_id, text, **k):
        if self.blocked: raise Forbidden("bot can't initiate conversation")
        self.sent.append(text)


def person(n=7, tier="free"):
    u = User(email=f"p{n}@x.io", full_name="P", auth_provider="email", telegram_user_id=str(n), subscription_tier=tier)
    db.session.add(u); db.session.commit()
    return u


def test_setup_continues_after_start_when_the_dm_was_blocked(env):
    app, _ = env
    person()
    bot = Bot(blocked=True)
    chat = NS(id=OLD, title="Team [x]_1", username=None)
    asyncio.run(hub_consent.handle_bot_added_to_group(bot, app, chat, "7"))
    assert bot.sent == []
    bot.blocked = False
    assert asyncio.run(hub_consent.resume_pending_groups(bot, app, 7)) == 1
    assert "Do you want me to start observing" in bot.sent[0] and "\\[x]\\_1" in bot.sent[0]
    assert asyncio.run(hub_consent.resume_pending_groups(bot, app, 7)) == 0


def test_person_without_account_is_told_how_to_connect(env):
    app, _ = env
    bot = Bot()
    asyncio.run(hub_consent.handle_bot_added_to_group(bot, app, NS(id=OLD, title="T", username=None), "8"))
    assert "/start" in bot.sent[0] and HubConnectedGroup.query.count() == 0


@pytest.mark.parametrize("bot,tier,admin_note,ai_note", [
    (Bot(), "free", True, False),
    (Bot(), "free-switched-off", True, True),
    (Bot(status="administrator"), "pro", False, False),
    (Bot(reads_all=True), "pro", False, False),
])
def test_confirmation_says_what_is_missing(env, monkeypatch, bot, tier, admin_note, ai_note):
    app, _ = env
    if tier == "free-switched-off":
        from backend import ai_config
        monkeypatch.setattr(ai_config, "echo_free_tokens", lambda: 0)
    person(tier=tier.split("-")[0])
    edits = []
    async def edit(text, **k): edits.append(text)
    asyncio.run(hub_consent._confirm_consent(NS(edit_message_text=edit), bot, app, 7, OLD))
    assert HubConnectedGroup.query.one().is_active
    assert ("make me an admin" in edits[0], "doesn't include AI" in edits[0]) == (admin_note, ai_note)
    assert bot.sent == []  # private group: no introduction offered


@pytest.mark.parametrize("running,code", [(False, 503), (True, 200)])
def test_messages_sent_while_echo_starts_are_asked_for_again(env, monkeypatch, running, code):
    import threading
    from telegram import Bot as TgBot
    from backend.config import Config
    from backend.routes.telegram_updates import telegram_updates_bp
    app, _ = env
    monkeypatch.setattr(Config, "ECHO_BOT_TOKEN", "1:x")
    monkeypatch.setattr(Config, "TELEGRAM_WEBHOOK_SECRET", "s", raising=False)
    app.register_blueprint(telegram_updates_bp)
    url = next(str(r) for r in app.url_map.iter_rules() if str(r).endswith("/echo-bot-update"))
    post = lambda: app.test_client().post(url, json={"update_id": 1}, headers={"X-Telegram-Bot-Api-Secret-Token": "s"})
    assert post().status_code == 503  # not created yet
    seen = []
    async def process(update): seen.append(update.update_id)
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    try:
        app.echo_bot_instance = NS(loop=loop, application=NS(running=running, bot=TgBot("1:x"), process_update=process))
        while not loop.is_running(): pass
        assert post().status_code == code and seen == ([1] if running else [])
    finally:
        loop.call_soon_threadsafe(loop.stop)
        thread.join(5)
