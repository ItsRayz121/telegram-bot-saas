"""'Continue with Discord' (/api/auth/discord) and the Guildizer bridge (/api/internal/guildizer/account).

Run from the repo root:  .venv/Scripts/python -m pytest backend/tests/test_discord_signin.py
"""
import os
import secrets

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-with-enough-length-1234")
os.environ.setdefault("ENCRYPTION_KEY", "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmE=")
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
from flask import Flask
from flask_jwt_extended import JWTManager
from itsdangerous import URLSafeTimedSerializer

from backend.models import db, User, Referral
import backend.assistant.hub_models  # noqa: F401  (registers hub tables referenced by FKs)
from backend.routes import auth as auth_mod
from backend.routes import discord_signin as ds
from backend.routes.auth import auth_bp
from backend.middleware import rate_limit as rl
from backend import platform_config as pc

SECRET = "bridge-secret-for-tests"


def ticket(discord_id="111", secret=SECRET, **claims):
    body = {"d": discord_id, "u": "neo", "n": "Neo Anderson", "j": secrets.token_hex(8), **claims}
    return URLSafeTimedSerializer(secret, salt=ds.TICKET_SALT).dumps(body)


@pytest.fixture()
def app(monkeypatch):
    rl._fallback_counts.clear()
    ds._used_local.clear()
    monkeypatch.setattr(rl, "_get_redis", lambda: None)
    monkeypatch.setattr(auth_mod, "_get_redis", lambda: None)
    monkeypatch.setattr(ds.Config, "GUILDIZER_BRIDGE_SECRET", SECRET, raising=False)
    monkeypatch.setattr(auth_mod, "_send_welcome_async", lambda *a, **k: None)
    monkeypatch.setattr(auth_mod, "_reward_referrer_async", lambda *a, **k: None)
    pc.invalidate_cache()
    a = Flask(__name__)
    a.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", JWT_SECRET_KEY=os.environ["JWT_SECRET_KEY"],
                    JWT_TOKEN_LOCATION=["headers", "cookies"], JWT_COOKIE_CSRF_PROTECT=False,
                    TESTING=True, SECRET_KEY="x",
                    SQLALCHEMY_ENGINE_OPTIONS={"connect_args": {"check_same_thread": False}})
    db.init_app(a)
    JWTManager(a)
    a.register_blueprint(auth_bp)
    a.register_blueprint(ds.discord_signin_bp)
    with a.app_context():
        db.create_all()
    yield a
    with a.app_context():
        pc.invalidate_cache()


def signin(client, t, **extra):
    return client.post("/api/auth/discord", json={"ticket": t, "tos_accepted": True, **extra})


def make_user(app, **kw):
    with app.app_context():
        u = User(full_name="Existing", auth_provider="email", email_verified=True,
                 referral_code=secrets.token_hex(4), **kw)
        db.session.add(u)
        db.session.commit()
        return u.id


def test_config_reports_enabled_only_with_secret(app, monkeypatch):
    c = app.test_client()
    assert c.get("/api/auth/discord/config").get_json() == {"enabled": True}
    monkeypatch.setattr(ds.Config, "GUILDIZER_BRIDGE_SECRET", "", raising=False)
    assert c.get("/api/auth/discord/config").get_json() == {"enabled": False}


def test_new_discord_user_gets_account_with_trial_and_email(app):
    r = signin(app.test_client(), ticket(e="neo@example.com"))
    assert r.status_code == 201, r.get_json()
    body = r.get_json()
    assert body["created"] is True and body["token"]
    with app.app_context():
        u = User.query.filter_by(discord_user_id="111").one()
        assert u.email == "neo@example.com" and u.email_verified is True
        assert u.auth_provider == "discord" and u.subscription_tier == "pro" and u.trial_ends_at
        assert u.full_name == "Neo Anderson"


def test_new_discord_user_without_email(app):
    r = signin(app.test_client(), ticket())
    assert r.status_code == 201
    with app.app_context():
        u = User.query.filter_by(discord_user_id="111").one()
        assert u.email is None and u.email_verified is False and u.auth_provider == "discord"


def test_second_signin_reuses_account(app):
    c = app.test_client()
    first = signin(c, ticket()).get_json()["user"]["id"]
    r = signin(c, ticket())
    assert r.status_code == 200 and r.get_json()["created"] is False
    assert r.get_json()["user"]["id"] == first
    with app.app_context():
        assert User.query.count() == 1


def test_linked_account_from_guildizer_signs_in_that_account(app):
    uid = make_user(app, email="owner@example.com")
    r = signin(app.test_client(), ticket(discord_id="222", t=uid))
    assert r.status_code == 200 and r.get_json()["user"]["id"] == uid
    with app.app_context():
        # Not remembered on Telegizer: the Guildizer link stays the only way in.
        assert db.session.get(User, uid).discord_user_id is None


def test_after_disconnecting_discord_signin_no_longer_opens_the_account(app):
    uid = make_user(app, email="owner@example.com")
    assert signin(app.test_client(), ticket(discord_id="222", t=uid)).status_code == 200
    # Discord disconnected in Settings: Guildizer no longer puts `t` in the ticket.
    r = signin(app.test_client(), ticket(discord_id="222", e="owner@example.com"))
    assert r.status_code == 409 and r.get_json()["code"] == "DISCORD_EMAIL_EXISTS"
    r = signin(app.test_client(), ticket(discord_id="222"))
    assert r.status_code == 201 and r.get_json()["user"]["id"] != uid


def test_a_non_discord_account_with_a_stale_discord_id_is_not_opened(app):
    uid = make_user(app, email="old@example.com", discord_user_id="333")
    r = signin(app.test_client(), ticket(discord_id="333"))
    # Never opens the email account: the leftover id is cleared and a Discord account made.
    assert r.status_code == 201 and r.get_json()["user"]["id"] != uid
    with app.app_context():
        assert db.session.get(User, uid).discord_user_id is None


def test_passwordless_discord_account_can_be_deleted_with_typed_confirm(app):
    c = app.test_client()
    tok = signin(c, ticket(discord_id="444")).get_json()["token"]
    h = {"Authorization": f"Bearer {tok}"}
    r = c.delete("/api/auth/account", json={}, headers=h)
    assert r.status_code == 400 and r.get_json()["code"] == "CONFIRM_REQUIRED"
    r = c.delete("/api/auth/account", json={"confirm": "DELETE"}, headers=h)
    assert r.status_code == 200
    with app.app_context():
        assert User.query.filter_by(discord_user_id="444").first() is None


def test_password_account_still_needs_the_password(app):
    uid = make_user(app, email="pw@example.com")
    from flask_jwt_extended import create_access_token
    with app.app_context():
        tok = create_access_token(identity=str(uid))
    r = app.test_client().delete("/api/auth/account", json={"confirm": "DELETE"},
                                 headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 400 and "Password is required" in r.get_json()["error"]


def test_existing_email_is_not_merged(app):
    make_user(app, email="neo@example.com")
    r = signin(app.test_client(), ticket(e="neo@example.com"))
    assert r.status_code == 409 and r.get_json()["code"] == "DISCORD_EMAIL_EXISTS"


def test_ticket_is_single_use(app):
    t = ticket()
    c = app.test_client()
    assert signin(c, t).status_code == 201
    r = signin(c, t)
    assert r.status_code == 401 and r.get_json()["code"] == "DISCORD_TICKET_USED"


def test_forged_and_expired_tickets_refused(app, monkeypatch):
    c = app.test_client()
    assert signin(c, ticket(secret="wrong")).get_json()["code"] == "DISCORD_TICKET_INVALID"
    monkeypatch.setattr(ds, "TICKET_MAX_AGE", -1)
    assert signin(c, ticket()).get_json()["code"] == "DISCORD_TICKET_INVALID"


def test_tos_required_for_new_account(app):
    r = app.test_client().post("/api/auth/discord", json={"ticket": ticket()})
    assert r.status_code == 400 and r.get_json()["code"] == "TOS_REQUIRED"


def test_kill_switch(app, monkeypatch):
    monkeypatch.setattr(pc, "is_feature_enabled", lambda key, default=True: key != "discord_signin_enabled")
    r = signin(app.test_client(), ticket())
    assert r.status_code == 403 and r.get_json()["code"] == "DISCORD_SIGNIN_DISABLED"


def test_banned_linked_account_refused(app):
    uid = make_user(app, email="bad@example.com", is_banned=True)
    assert signin(app.test_client(), ticket(t=uid)).status_code == 403


def test_referral_code_is_recorded(app):
    referrer = make_user(app, email="ref@example.com")
    with app.app_context():
        code = db.session.get(User, referrer).referral_code
    assert signin(app.test_client(), ticket(e="new@example.com"), ref=code).status_code == 201
    with app.app_context():
        assert Referral.query.filter_by(referrer_user_id=referrer).count() == 1


def test_bridge_account_needs_secret(app):
    uid = make_user(app, email="x@example.com")
    c = app.test_client()
    assert c.get(f"/api/internal/guildizer/account?user_id={uid}").status_code == 404
    assert c.get(f"/api/internal/guildizer/account?user_id={uid}",
                 headers={"X-Bridge-Secret": "nope"}).status_code == 404
    r = c.get(f"/api/internal/guildizer/account?user_id={uid}", headers={"X-Bridge-Secret": SECRET})
    assert r.status_code == 200
    body = r.get_json()
    assert body["first_name"] == "Existing" and body["referral_link"].endswith("/r/" + body["referral_code"])
    assert body["referrals_approved"] == 0 and body["milestones"]
