"""Public landing-page stats: the moderation counter must count the event names the bots
actually write (official: BotEvent mod_* / automod_action; custom bots: AuditLog), not
reversals or non-moderation events.

Run from the repo root:  python -m pytest backend/tests/test_platform_stats.py
"""
import os

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-with-enough-length-1234")
os.environ.setdefault("ENCRYPTION_KEY", "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmE=")
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
from flask import Flask

from backend.models import db, User, TelegramGroup, BotEvent, Bot, Group, AuditLog
import backend.assistant.hub_models  # noqa: F401  (registers hub tables referenced by FKs)
from backend.routes import platform_stats as ps
from backend.routes.platform_stats import platform_stats_bp
from backend.middleware import rate_limit as rl


@pytest.fixture()
def client(monkeypatch):
    rl._fallback_counts.clear()
    ps._stats_cache["body"] = None   # the endpoint caches for 60 s
    monkeypatch.setattr(rl, "_get_redis", lambda: None)
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", TESTING=True, SECRET_KEY="x",
                      SQLALCHEMY_ENGINE_OPTIONS={"connect_args": {"check_same_thread": False}})
    db.init_app(app)
    app.register_blueprint(platform_stats_bp)
    with app.app_context():
        db.create_all()
        owner = User(email="o@x.io", full_name="O", auth_provider="email")
        db.session.add(owner)
        db.session.flush()
        db.session.add(TelegramGroup(telegram_group_id="-100A", title="A", owner_user_id=owner.id,
                                     bot_status="active"))
        # Official bot: 4 enforcement events, plus a reversal and a non-moderation event.
        for et in ("mod_ban", "mod_warn", "automod_action", "automod_action",
                   "mod_unban", "group_linked"):
            db.session.add(BotEvent(telegram_group_id="-100A", event_type=et, message="x"))
        bot = Bot(user_id=owner.id, bot_token="enc", bot_token_hash="h1", bot_username="b")
        db.session.add(bot)
        db.session.flush()
        g = Group(bot_id=bot.id, telegram_group_id="-200C", group_name="C", settings={})
        db.session.add(g)
        db.session.flush()
        # Custom bot: a manual warn, an AutoMod delete, an auto-ban (3), plus an unmute and a raid note.
        for at in ("warn", "automod_delete", "auto_ban", "unmute", "raid_mode_activated"):
            db.session.add(AuditLog(group_id=g.id, action_type=at, moderator_id="42"))
        # One AutoMod warn really writes TWO rows (add_warning + log_action) — it must count once (1 more).
        db.session.add(AuditLog(group_id=g.id, action_type="warn", moderator_id="automod"))
        db.session.add(AuditLog(group_id=g.id, action_type="automod_warn", moderator_id="automod"))
        db.session.commit()
    return app.test_client()


def test_mod_actions_count_real_event_names_from_both_bot_types(client):
    body = client.get("/api/platform-stats").get_json()
    assert body["total_mod_actions"] == 8   # 4 official + 3 custom + 1 AutoMod warn
