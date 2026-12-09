"""'Continue with Telegram' on the website (/api/auth/telegram/*), confirmed in the official bot.

Run from the repo root:  .venv/Scripts/python -m pytest backend/tests/test_telegram_signin.py
"""
import os
import secrets
import time
from types import SimpleNamespace

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-with-enough-length-1234")
os.environ.setdefault("ENCRYPTION_KEY", "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmE=")
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
from flask import Flask
from flask_jwt_extended import JWTManager

from backend.models import db, User, UserTelegramAccount
import backend.assistant.hub_models  # noqa: F401  (registers hub tables referenced by FKs)
from backend.routes import auth as auth_mod
from backend.routes import telegram_signin as ts
from backend.routes.auth import auth_bp
from backend.middleware import rate_limit as rl
from backend import platform_config as pc


class FakeRedis:
    """Just the calls the sign-in uses: get / set(ex, nx, xx) / ttl / delete."""

    def __init__(self):
        self.data = {}

    def _alive(self, key):
        v = self.data.get(key)
        if v and v[1] < time.time():
            self.data.pop(key, None)
            return None
        return v

    def get(self, key):
        v = self._alive(key)
        return v[0] if v else None

    def set(self, key, value, ex=None, nx=False, xx=False):
        exists = self._alive(key) is not None
        if (nx and exists) or (xx and not exists):
            return None
        self.data[key] = (value, time.time() + (ex or 3600))
        return True

    def ttl(self, key):
        v = self._alive(key)
        return int(v[1] - time.time()) if v else -2

    def delete(self, key):
        return 1 if self.data.pop(key, None) is not None else 0


@pytest.fixture()
def redis():
    return FakeRedis()


@pytest.fixture()
def app(monkeypatch, redis):
    rl._fallback_counts.clear()
    monkeypatch.setattr(rl, "_get_redis", lambda: None)
    monkeypatch.setattr(auth_mod, "_get_redis", lambda: None)
    monkeypatch.setattr(ts, "_redis", lambda: redis)
    monkeypatch.setattr(ts.Config, "TELEGRAM_BOT_USERNAME", "TelegizerBot", raising=False)
    monkeypatch.setattr(ts.Config, "TELEGRAM_BOT_TOKEN", "123:abc", raising=False)
    pc.invalidate_cache()
    a = Flask(__name__)
    a.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", JWT_SECRET_KEY=os.environ["JWT_SECRET_KEY"],
                    JWT_TOKEN_LOCATION=["headers", "cookies"], JWT_COOKIE_CSRF_PROTECT=False,
                    TESTING=True, SECRET_KEY="x",
                    SQLALCHEMY_ENGINE_OPTIONS={"connect_args": {"check_same_thread": False}})
    db.init_app(a)
    JWTManager(a)
    a.register_blueprint(auth_bp)
    a.register_blueprint(ts.telegram_signin_bp)
    with a.app_context():
        db.create_all()
    yield a
    with a.app_context():
        pc.invalidate_cache()


TG = SimpleNamespace(id=424242, username="neo", first_name="Neo", last_name="Anderson")


def start(client, **body):
    r = client.post("/api/auth/telegram/start", json=body,
                    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0) Chrome/120.0 Safari/537.36"})
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def poll(client, s, **extra):
    return client.post("/api/auth/telegram/poll",
                       json={"token": s["token"], "secret": s["secret"], "tos_accepted": True, **extra})


def test_config_and_start_link(app):
    c = app.test_client()
    assert c.get("/api/auth/telegram/config").get_json() == {"enabled": True}
    s = start(c)
    assert s["url"] == f"https://t.me/TelegizerBot?start=login_{s['token']}"
    assert len("login_" + s["token"]) <= 64 and s["secret"] not in s["url"]
    assert ts.load_request(s["token"])["ua"] == "Chrome on Windows"


def test_kill_switch_hides_and_refuses(app):
    c = app.test_client()
    with app.app_context():
        pc.set_feature_flag("telegram_signin_enabled", False)
        pc.invalidate_cache()
    assert c.get("/api/auth/telegram/config").get_json() == {"enabled": False}
    assert c.post("/api/auth/telegram/start", json={}).status_code == 403


def test_pending_until_approved_then_new_account(app):
    c = app.test_client()
    s = start(c)
    assert poll(c, s).get_json() == {"status": "pending"}
    assert ts.approve_request(s["token"], TG)
    r = poll(c, s)
    assert r.status_code == 201, r.get_json()
    body = r.get_json()
    assert body["created"] is True and body.get("token")
    with app.app_context():
        u = User.query.filter_by(telegram_user_id="424242").one()
        assert u.auth_provider == "telegram" and u.full_name == "Neo Anderson" and u.telegram_username == "neo"
    # Single use: the same token + secret can't sign in twice.
    assert poll(c, s).status_code == 410


def test_wrong_secret_gets_nothing(app):
    c = app.test_client()
    s = start(c)
    ts.approve_request(s["token"], TG)
    r = c.post("/api/auth/telegram/poll", json={"token": s["token"], "secret": "guess", "tos_accepted": True})
    assert r.status_code == 410
    assert poll(c, s).status_code == 201          # the real browser still can


def test_existing_account_by_linked_telegram(app):
    c = app.test_client()
    with app.app_context():
        u = User(full_name="Has email", email="a@b.co", auth_provider="email", email_verified=True,
                 referral_code=secrets.token_hex(4))
        db.session.add(u)
        db.session.flush()
        db.session.add(UserTelegramAccount(user_id=u.id, telegram_user_id="424242"))
        db.session.commit()
        uid = u.id
    s = start(c)
    ts.approve_request(s["token"], TG)
    r = poll(c, s)
    assert r.status_code == 200 and r.get_json()["created"] is False
    assert r.get_json()["user"]["id"] == uid
    with app.app_context():
        assert User.query.count() == 1


def test_denied_in_telegram(app):
    c = app.test_client()
    s = start(c)
    assert ts.deny_request(s["token"])
    assert not ts.approve_request(s["token"], TG)   # decided once
    r = poll(c, s)
    assert r.status_code == 403 and r.get_json()["code"] == "TELEGRAM_DENIED"
    with app.app_context():
        assert User.query.count() == 0


def test_new_account_needs_terms(app):
    c = app.test_client()
    s = start(c)
    ts.approve_request(s["token"], TG)
    r = c.post("/api/auth/telegram/poll", json={"token": s["token"], "secret": s["secret"]})
    assert r.status_code == 400 and r.get_json()["code"] == "TOS_REQUIRED"


def test_bad_tokens_are_rejected(app):
    assert ts.load_request("../../etc") is None
    assert ts.load_request("") is None
    assert not ts.approve_request("x" * 22, TG)


def test_bot_buttons_approve_and_deny(app):
    import asyncio
    from telegram.constants import ChatType
    from backend import official_bot as ob

    class Q:
        def __init__(self, data):
            self.data, self.from_user, self.edited = data, TG, None

        async def answer(self):
            pass

        async def edit_message_text(self, text):
            self.edited = text

    def update(data):
        return SimpleNamespace(callback_query=Q(data), effective_chat=SimpleNamespace(id=1, type=ChatType.PRIVATE))

    c = app.test_client()
    s = start(c)
    u = update(f"tglogin:yes:{s['token']}")
    asyncio.run(ob.on_web_login_action(u, SimpleNamespace(bot=None)))
    assert "signed in" in u.callback_query.edited
    assert ts.load_request(s["token"])["tg"]["id"] == "424242"
    u2 = update(f"tglogin:no:{s['token']}")                 # already decided
    asyncio.run(ob.on_web_login_action(u2, SimpleNamespace(bot=None)))
    assert "expired" in u2.callback_query.edited

    s2 = start(c)
    u3 = update(f"tglogin:no:{s2['token']}")
    asyncio.run(ob.on_web_login_action(u3, SimpleNamespace(bot=None)))
    assert "Nobody was signed in" in u3.callback_query.edited
    assert ts.load_request(s2["token"])["st"] == "denied"
