"""Live dashboard bits: bot online dot, live member count, latest moderation actions.
Run from discord-board/backend:  python -m pytest tests/test_guild_pulse.py
Throwaway SQLite database; Discord is never contacted (discord_api is faked)."""
import os
import sys
import tempfile
from datetime import datetime, timedelta

os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "pulse.db"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

USER, OTHER, G = 5501, 5502, 5510


@pytest.fixture(scope="module")
def app():
    import app as appmod
    from database import SessionLocal, init_db
    from models import Guild, User, UserGuild
    init_db()
    db = SessionLocal()
    db.merge(User(id=USER, username="ana"))
    db.merge(User(id=OTHER, username="bo"))
    db.merge(Guild(id=G, name="Pixel", bot_present=True, member_count=10))
    db.merge(UserGuild(user_id=USER, guild_id=G, can_manage=True, is_owner=True))
    db.commit()
    db.close()
    return appmod.create_app()


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    import discord_api
    import guild_pulse
    guild_pulse._counts.clear()
    calls = []

    def fake_counts(gid, token=None):
        calls.append(gid)
        return {"approximate_member_count": 42, "approximate_presence_count": 7}
    monkeypatch.setattr(discord_api, "get_guild_counts", fake_counts)
    monkeypatch.delenv("GUILDIZER_LIVE_PULSE_ENABLED", raising=False)
    return calls


def _client(app, uid=USER):
    import auth
    from config import Config
    c = app.test_client()
    c.set_cookie(Config.SESSION_COOKIE_NAME, auth._issue_session(uid, auth._user_epoch(uid) or 0))
    return c


def _db():
    from database import SessionLocal
    return SessionLocal()


def test_counts_are_live_and_cached(app, fresh):
    c = _client(app)
    a = c.get(f"/api/guilds/{G}/pulse").get_json()
    b = c.get(f"/api/guilds/{G}/pulse").get_json()
    assert a["member_count"] == 42 and a["online_count"] == 7 and b == a
    assert fresh == [G]                                    # one Discord call for two polls
    from models import Guild
    db = _db()
    assert db.get(Guild, G).member_count == 42             # stored for the header/list too
    db.close()


def test_discord_down_falls_back_to_stored_count(app, monkeypatch):
    import discord_api

    def boom(*a, **k):
        raise RuntimeError("down")
    monkeypatch.setattr(discord_api, "get_guild_counts", boom)
    d = _client(app).get(f"/api/guilds/{G}/pulse").get_json()
    assert d["member_count"] >= 10 and d["online_count"] is None


def test_bot_online_follows_heartbeat(app):
    import guild_pulse
    from models import BotHeartbeat
    db = _db()
    db.query(BotHeartbeat).delete()
    db.commit()
    assert _client(app).get(f"/api/guilds/{G}/pulse").get_json()["bot_online"] is None   # never seen: say nothing
    guild_pulse.heartbeat(db, None)
    db.commit()
    assert _client(app).get(f"/api/guilds/{G}/pulse").get_json()["bot_online"] is True
    db.get(BotHeartbeat, 0).beat_at = datetime.utcnow() - timedelta(minutes=10)
    db.commit()
    db.close()
    assert _client(app).get(f"/api/guilds/{G}/pulse").get_json()["bot_online"] is False


def test_recent_shows_latest_three_real_actions(app):
    import protection
    db = _db()
    for i, action in enumerate(["deleted", "none", "timeout", "warned", "ban"]):
        protection.log_event(db, G, "spam", action, username=f"u{i}")
    db.commit()
    db.close()
    recent = _client(app).get(f"/api/guilds/{G}/pulse").get_json()["recent"]
    assert [r["action"] for r in recent] == ["ban", "warned", "timeout"]


def test_strangers_are_refused(app):
    assert _client(app, OTHER).get(f"/api/guilds/{G}/pulse").status_code == 403
    assert app.test_client().get(f"/api/guilds/{G}/pulse").status_code == 401


def test_kill_switch_hides_it(app, monkeypatch):
    monkeypatch.setenv("GUILDIZER_LIVE_PULSE_ENABLED", "0")
    assert _client(app).get(f"/api/guilds/{G}/pulse").status_code == 404


def test_heartbeat_upserts_one_row_per_identity(app):
    import guild_pulse
    from models import BotHeartbeat
    db = _db()
    guild_pulse.heartbeat(db, 77)
    db.commit()
    guild_pulse.heartbeat(db, 77)
    db.commit()
    assert db.query(BotHeartbeat).filter(BotHeartbeat.identity == 77).count() == 1
    db.close()
