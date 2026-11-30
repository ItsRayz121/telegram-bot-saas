"""'Continue with Google' (/api/auth/google): new account, repeat sign-in, linking an existing account,
pre-account-takeover protection, bad tokens, kill switch, 2FA, bans, referrals — and that email
registration and password login still behave as before.

Run from the repo root:  python -m pytest backend/tests/test_google_signin.py

Google's token check is replaced by a stub (`_verify_google_credential`); everything after it is real.
"""
import os

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-with-enough-length-1234")
os.environ.setdefault("ENCRYPTION_KEY", "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmE=")
os.environ.setdefault("DATABASE_URL", "sqlite://")

import bcrypt
import pytest
from flask import Flask
from flask_jwt_extended import JWTManager

from backend.models import db, User, Referral
import backend.assistant.hub_models  # noqa: F401  (registers hub tables referenced by FKs)
from backend.routes import auth as auth_mod
from backend.routes.auth import auth_bp
from backend.middleware import rate_limit as rl
from backend import platform_config as pc

CLIENT_ID = "test-client.apps.googleusercontent.com"
TOKENS = {
    "alice": {"sub": "g-alice", "email": "alice@gmail.com", "email_verified": True, "name": "Alice Admin",
              "iss": "accounts.google.com"},
    "bob": {"sub": "g-bob", "email": "bob@gmail.com", "email_verified": True, "name": "Bob",
            "iss": "accounts.google.com"},
    "unverified": {"sub": "g-x", "email": "x@gmail.com", "email_verified": False, "iss": "accounts.google.com"},
    # Consumer Google account on a non-Gmail address: Google can't vouch for it today.
    "corp": {"sub": "g-corp", "email": "bob@oldcompany.com", "email_verified": True, "iss": "accounts.google.com"},
    # Google Workspace: hd matches the address domain, so Google is authoritative.
    "workspace": {"sub": "g-ws", "email": "carol@acme.io", "email_verified": True, "hd": "acme.io",
                  "iss": "accounts.google.com"},
}


@pytest.fixture()
def app(monkeypatch):
    rl._fallback_counts.clear()
    monkeypatch.setattr(rl, "_get_redis", lambda: None)
    monkeypatch.setattr(auth_mod, "_get_redis", lambda: None)
    monkeypatch.setattr(auth_mod.Config, "GOOGLE_CLIENT_ID", CLIENT_ID, raising=False)
    monkeypatch.setattr(auth_mod, "_verify_google_credential", lambda cred: TOKENS.get(cred))
    # No real email in tests.
    monkeypatch.setattr(auth_mod, "_send_welcome_async", lambda *a, **k: None)
    monkeypatch.setattr(auth_mod, "_send_verification_email_async", lambda *a, **k: None)
    monkeypatch.setattr(auth_mod, "_reward_referrer_async", lambda *a, **k: None)
    pc.invalidate_cache()

    a = Flask(__name__)
    a.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", JWT_SECRET_KEY=os.environ["JWT_SECRET_KEY"],
                    JWT_TOKEN_LOCATION=["headers", "cookies"], JWT_COOKIE_CSRF_PROTECT=False,
                    TESTING=True, SECRET_KEY="x",
                    SQLALCHEMY_ENGINE_OPTIONS={"connect_args": {"check_same_thread": False}})
    db.init_app(a)
    jwt = JWTManager(a)

    @jwt.token_in_blocklist_loader
    def _revoked(_h, payload):
        return auth_mod.is_token_revoked(payload)
    a.register_blueprint(auth_bp)
    with a.app_context():
        db.create_all()
    yield a
    with a.app_context():
        pc.invalidate_cache()


def google(client, cred, **extra):
    return client.post("/api/auth/google", json={"credential": cred, "tos_accepted": True, **extra})


def make_user(app, email, password="secret123", verified=True, **kw):
    with app.app_context():
        u = User(email=email, full_name="Existing", auth_provider="email", email_verified=verified,
                 password_hash=bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode() if password else None,
                 referral_code=email[:6], **kw)
        db.session.add(u)
        db.session.commit()
        return u.id


def test_new_google_user_gets_a_verified_account_with_trial(app):
    c = app.test_client()
    r = google(c, "alice")
    assert r.status_code == 201
    body = r.get_json()
    assert body["created"] is True and body["token"]
    assert body["user"]["email"] == "alice@gmail.com" and body["user"]["google_linked"] is True
    assert body["user"]["has_password"] is False
    assert any("access_token" in h for h in r.headers.getlist("Set-Cookie"))
    with app.app_context():
        u = User.query.filter_by(email="alice@gmail.com").one()
        assert u.email_verified is True and u.google_sub == "g-alice" and u.password_hash is None
        assert u.full_name == "Alice Admin" and u.subscription_tier == "pro" and u.trial_used is True


def test_signing_in_again_finds_the_same_account(app):
    c = app.test_client()
    assert google(c, "alice").status_code == 201
    r = google(c, "alice")
    assert r.status_code == 200 and r.get_json()["created"] is False
    with app.app_context():
        assert User.query.filter_by(email="alice@gmail.com").count() == 1


def test_existing_verified_account_is_linked_and_keeps_its_password(app):
    uid = make_user(app, "alice@gmail.com", verified=True)
    r = google(app.test_client(), "alice")
    assert r.status_code == 200 and r.get_json()["created"] is False
    with app.app_context():
        u = db.session.get(User, uid)
        assert u.google_sub == "g-alice" and u.password_hash is not None


def test_unverified_squatter_password_is_cleared_when_owner_signs_in(app):
    import time
    from flask_jwt_extended import create_refresh_token
    rid = make_user(app, "attacker@x.io")
    uid = make_user(app, "alice@gmail.com", verified=False)
    with app.app_context():
        u = db.session.get(User, uid)
        u.totp_enabled = True
        u.totp_secret = "JBSWY3DPEHPK3PXP"  # squatter turned on 2FA while unverified
        db.session.add(Referral(referrer_user_id=rid, referred_user_id=uid, referral_code="att", status="pending"))
        db.session.commit()
        squatter_refresh = create_refresh_token(identity=str(uid))
    time.sleep(1.1)  # the cutoff is whole seconds
    r = google(app.test_client(), "alice")
    assert r.status_code == 200 and r.get_json()["token"]  # owner is in: the squatter's 2FA is gone
    with app.app_context():
        u = db.session.get(User, uid)
        assert u.email_verified is True and u.password_hash is None and u.google_sub == "g-alice"
        assert u.totp_enabled is False and u.totp_secret is None and u.sessions_valid_after is not None
        assert Referral.query.filter_by(referred_user_id=uid).one().status == "suspicious"
    # the squatter's old refresh token is dead; the owner's new session works
    assert app.test_client().post("/api/auth/refresh", headers={"Authorization": f"Bearer {squatter_refresh}"}).status_code == 401
    with app.app_context():
        fresh = create_refresh_token(identity=str(uid))
    assert app.test_client().post("/api/auth/refresh", headers={"Authorization": f"Bearer {fresh}"}).status_code == 200
    # the old password no longer works
    r = app.test_client().post("/api/auth/login", json={"email": "alice@gmail.com", "password": "secret123"})
    assert r.status_code == 401 and r.get_json()["code"] == "GOOGLE_ACCOUNT"


def test_email_linked_to_another_google_account_is_refused(app):
    make_user(app, "alice@gmail.com", google_sub="g-someone-else")
    r = google(app.test_client(), "alice")
    assert r.status_code == 409 and r.get_json()["code"] == "GOOGLE_ACCOUNT_MISMATCH"


def test_bad_or_unverified_tokens_are_rejected(app):
    c = app.test_client()
    assert google(c, "forged").status_code == 401
    r = google(c, "unverified")
    assert r.status_code == 401 and r.get_json()["code"] == "GOOGLE_EMAIL_UNVERIFIED"
    assert c.post("/api/auth/google", json={}).status_code == 400
    with app.app_context():
        assert User.query.count() == 0


def test_new_account_needs_terms_and_open_registrations(app):
    c = app.test_client()
    r = c.post("/api/auth/google", json={"credential": "alice"})
    assert r.status_code == 400 and r.get_json()["code"] == "TOS_REQUIRED"
    with app.app_context():
        pc.set_feature_flag("registrations_enabled", False)
    r = google(c, "alice")
    assert r.status_code == 403 and r.get_json()["code"] == "REGISTRATIONS_DISABLED"


def test_kill_switch_hides_button_and_refuses(app):
    c = app.test_client()
    assert c.get("/api/auth/google/config").get_json() == {"enabled": True, "client_id": CLIENT_ID}
    with app.app_context():
        pc.set_feature_flag("google_signin_enabled", False)
    assert c.get("/api/auth/google/config").get_json() == {"enabled": False, "client_id": None}
    r = google(c, "alice")
    assert r.status_code == 403 and r.get_json()["code"] == "GOOGLE_SIGNIN_DISABLED"


def test_two_factor_still_applies(app):
    uid = make_user(app, "alice@gmail.com", google_sub="g-alice")
    with app.app_context():
        u = db.session.get(User, uid)
        u.totp_enabled = True
        u.totp_secret = "JBSWY3DPEHPK3PXP"
        db.session.commit()
    r = google(app.test_client(), "alice")
    body = r.get_json()
    assert r.status_code == 200 and body["requires_2fa"] is True and body["totp_pending_token"]
    assert "token" not in body
    assert not any("access_token" in h for h in r.headers.getlist("Set-Cookie"))


def test_banned_user_cannot_get_in(app):
    make_user(app, "alice@gmail.com", google_sub="g-alice", is_banned=True, ban_reason="spam")
    r = google(app.test_client(), "alice")
    assert r.status_code == 403


def test_referral_is_recorded_and_approved_for_google_signup(app):
    rid = make_user(app, "ref@x.io")
    with app.app_context():
        code = db.session.get(User, rid).referral_code
    assert google(app.test_client(), "bob", ref=code).status_code == 201
    with app.app_context():
        bob = User.query.filter_by(email="bob@gmail.com").one()
        ref = Referral.query.filter_by(referred_user_id=bob.id).one()
        assert ref.referrer_user_id == rid and ref.status == "approved"


def test_email_registration_and_password_login_unchanged(app):
    c = app.test_client()
    r = c.post("/api/auth/register", json={"email": "new@x.io", "password": "longenough", "full_name": "New",
                                           "tos_accepted": True, "aup_accepted": True})
    assert r.status_code == 201
    with app.app_context():
        u = User.query.filter_by(email="new@x.io").one()
        assert u.email_verified is False and u.google_sub is None and u.subscription_tier == "pro"
    assert c.post("/api/auth/login", json={"email": "new@x.io", "password": "wrongpass"}).status_code == 401
    ok = c.post("/api/auth/login", json={"email": "new@x.io", "password": "longenough"})
    assert ok.status_code == 200 and ok.get_json()["token"]


def test_existing_account_is_not_unlocked_by_a_non_authoritative_google_email(app):
    uid = make_user(app, "bob@oldcompany.com", verified=True)
    r = google(app.test_client(), "corp")
    assert r.status_code == 409 and r.get_json()["code"] == "GOOGLE_LINK_NEEDS_PASSWORD"
    with app.app_context():
        assert db.session.get(User, uid).google_sub is None


def test_workspace_domain_google_account_can_link(app):
    uid = make_user(app, "carol@acme.io", verified=True)
    assert google(app.test_client(), "workspace").status_code == 200
    with app.app_context():
        assert db.session.get(User, uid).google_sub == "g-ws"


def test_non_string_fields_are_rejected_cleanly(app):
    c = app.test_client()
    assert c.post("/api/auth/google", json={"credential": 123}).status_code == 400
    r = c.post("/api/auth/google", json={"credential": "bob", "tos_accepted": True, "ref": 5, "device_fingerprint": ["x"]})
    assert r.status_code == 201
    assert c.post("/api/auth/google", data="not json", content_type="application/json").status_code == 400
