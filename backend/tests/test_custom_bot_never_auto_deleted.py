"""A connected Telegram custom bot is never deleted automatically (only paused),
unless CUSTOM_BOT_LIFECYCLE_DELETE_ENABLED=1.

Run from the repo root:  python -m pytest backend/tests/test_custom_bot_never_auto_deleted.py
"""
import os
from datetime import datetime, timedelta

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-with-enough-length-1234")
os.environ.setdefault("ENCRYPTION_KEY", "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmE=")
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
from flask import Flask

from backend.models import db, User, CustomBot
import backend.assistant.hub_models  # noqa: F401
from backend import custom_bot_lifecycle as lc


@pytest.fixture()
def env(monkeypatch):
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", TESTING=True, SECRET_KEY="x",
                      SQLALCHEMY_ENGINE_OPTIONS={"connect_args": {"check_same_thread": False}})
    db.init_app(app)
    calls = {"deleted": [], "sent": []}
    monkeypatch.setattr(lc, "DRY_RUN", False)
    monkeypatch.setattr(lc, "delete_custom_bot", lambda bot: calls["deleted"].append(bot.id))
    monkeypatch.setattr(lc, "_send_dm", lambda bot, user, copy: calls["sent"].append(("dm", copy["dm"])))
    monkeypatch.setattr(lc, "_send_email", lambda user, copy: calls["sent"].append(("email", copy["email_subject"])))
    monkeypatch.setattr(lc, "_send_inapp", lambda user, copy, stage: calls["sent"].append(("inapp", stage)))
    monkeypatch.setattr(lc, "_bot_stats", lambda bot: (2, 50))
    with app.app_context():
        db.create_all()
        u = User(email="o@x.io", full_name="Owner", auth_provider="email")
        db.session.add(u)
        db.session.flush()
        bot = CustomBot(owner_user_id=u.id, bot_username="acme_bot", bot_token_encrypted="x",
                        status="paused", pause_reason="subscription_expired",
                        paused_at=datetime.utcnow() - timedelta(days=30),
                        retention_deadline_at=datetime.utcnow() - timedelta(days=15))
        db.session.add(bot)
        db.session.commit()
        yield app, bot, calls
        db.session.remove()
        db.drop_all()


def test_paused_bot_is_kept_and_no_deletion_warning_is_sent(env, monkeypatch):
    app, bot, calls = env
    monkeypatch.delenv("CUSTOM_BOT_LIFECYCLE_DELETE_ENABLED", raising=False)
    lc._run_grace_and_retention(datetime.utcnow())
    assert calls["deleted"] == []
    assert not any(stage in ("day_17", "day_22") for kind, stage in calls["sent"] if kind == "inapp")
    assert db.session.get(CustomBot, bot.id) is not None
    assert bot.to_dict()["retention_deadline_at"] is None       # dashboard shows no deletion date


def test_deletion_only_when_explicitly_enabled(env, monkeypatch):
    app, bot, calls = env
    monkeypatch.setenv("CUSTOM_BOT_LIFECYCLE_DELETE_ENABLED", "1")
    lc._run_grace_and_retention(datetime.utcnow())
    assert calls["deleted"] == []                    # the warning first, the delete a day later
    lc._run_grace_and_retention(datetime.utcnow())
    assert calls["deleted"] == [bot.id]


def test_pause_message_has_no_deadline_when_deletion_is_off(monkeypatch):
    monkeypatch.delenv("CUSTOM_BOT_LIFECYCLE_DELETE_ENABLED", raising=False)
    from types import SimpleNamespace
    fake = SimpleNamespace(id=1, bot_username="acme_bot")
    monkeypatch.setattr(lc, "_frontend_url", lambda: "https://t.example")
    for reason, stage in (("subscription_expired", "day_7"), ("trial_expired", "day_3")):
        copy = lc._copy_for(reason, stage, fake, 2, 50)
        assert "days to" not in copy["dm"] and "can't get" not in copy["dm"]
        assert "stays connected" in copy["dm"] and "Nothing is deleted" in copy["dm"]
