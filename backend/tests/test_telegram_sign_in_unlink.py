"""Unlinking the sign-in Telegram account keeps the user's other linked accounts.

Run from the repo root:  python -m pytest backend/tests/test_telegram_sign_in_unlink.py
"""
import base64
import os
from datetime import datetime, timedelta

os.environ.setdefault("SECRET_KEY", "test-secret")
# Throwaway test values, built here so secret scanners don't flag a literal.
os.environ.setdefault("JWT_SECRET_KEY", "test-" + "j" * 40)
os.environ.setdefault("ENCRYPTION_KEY", base64.urlsafe_b64encode(b"t" * 32).decode())
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token

from backend.models import db, User, UserTelegramAccount
import backend.assistant.hub_models  # noqa: F401
from backend.routes.settings import settings_bp

URL = "/api/account/telegram-accounts/sign-in"


@pytest.fixture()
def app():
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", JWT_SECRET_KEY=os.environ["JWT_SECRET_KEY"],
                      JWT_TOKEN_LOCATION=["headers"], TESTING=True, SECRET_KEY="x")
    db.init_app(app)
    JWTManager(app)
    app.register_blueprint(settings_bp, url_prefix="/api")
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


def _user(password=True):
    u = User(email="u@x.io", full_name="U", auth_provider="email",
             telegram_user_id="100", telegram_username="first", telegram_first_name="First",
             telegram_connected_at=datetime.utcnow())
    if password:
        u.password_hash = "x"
    db.session.add(u)
    db.session.commit()
    return u, {"Authorization": f"Bearer {create_access_token(identity=str(u.id))}"}


def test_other_accounts_stay_and_oldest_becomes_primary(app):
    u, h = _user()
    now = datetime.utcnow()
    db.session.add_all([
        UserTelegramAccount(user_id=u.id, telegram_user_id="200", telegram_username="second",
                            is_primary=False, linked_at=now - timedelta(days=2)),
        UserTelegramAccount(user_id=u.id, telegram_user_id="300", telegram_username="third",
                            is_primary=False, linked_at=now - timedelta(days=1)),
    ])
    db.session.commit()
    r = app.test_client().delete(URL, headers=h)
    assert r.status_code == 200, r.get_json()
    db.session.refresh(u)
    assert u.telegram_user_id == "200"
    rows = {a.telegram_user_id: a.is_primary for a in UserTelegramAccount.query.filter_by(user_id=u.id)}
    assert rows == {"200": True, "300": False}


def test_last_account_unlinks_fully(app):
    u, h = _user()
    r = app.test_client().delete(URL, headers=h)
    assert r.status_code == 200
    db.session.refresh(u)
    assert u.telegram_user_id is None and u.telegram_connected_at is None


def test_never_removes_the_only_way_to_sign_in(app):
    u, h = _user(password=False)
    r = app.test_client().delete(URL, headers=h)
    assert r.status_code == 400
    assert r.get_json()["code"] == "TELEGRAM_ONLY_ACCOUNT"
    db.session.refresh(u)
    assert u.telegram_user_id == "100"
