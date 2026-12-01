"""Discord servers must not "disappear" from the dashboard.
Run from discord-board/backend:  python -m pytest tests/test_session_persistence.py
Throwaway SQLite database; Discord is never contacted."""
import os
import sys
import tempfile
import time

os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "sp.db"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

USER, GA, GB = 6601, 6610, 6611


@pytest.fixture(scope="module")
def app():
    import app as appmod
    from database import SessionLocal, init_db
    from models import Guild, User, UserGuild
    init_db()
    db = SessionLocal()
    db.add(User(id=USER, username="u"))
    db.add_all([Guild(id=GA, name="A", bot_present=True), Guild(id=GB, name="B", bot_present=True)])
    db.flush()
    db.add_all([UserGuild(user_id=USER, guild_id=g, can_manage=True) for g in (GA, GB)])
    db.commit()
    db.close()
    return appmod.create_app()


def _old_token(seconds_ago):
    import auth
    real = time.time
    try:
        auth_time = real() - seconds_ago
        time.time = lambda: auth_time
        return auth._issue_session(USER, 0)
    finally:
        time.time = real


def _cookie(client, token):
    from config import Config
    client.set_cookie(Config.SESSION_COOKIE_NAME, token)


def test_active_session_is_renewed(app):
    from config import Config
    c = app.test_client()
    _cookie(c, _old_token(3 * 24 * 3600))           # signed in 3 days ago
    r = c.get("/auth/me")
    assert r.status_code == 200
    renewed = [h for h in r.headers.getlist("Set-Cookie") if h.startswith(Config.SESSION_COOKIE_NAME + "=")]
    assert renewed, "an active session must get a fresh cookie so it never hard-expires"


def test_fresh_session_not_rewritten_every_request(app):
    c = app.test_client()
    _cookie(c, _old_token(60))
    r = c.get("/auth/me")
    assert r.status_code == 200 and not r.headers.getlist("Set-Cookie")


def test_bearer_session_gets_no_cookie(app):
    c = app.test_client()
    r = c.get("/auth/me", headers={"Authorization": f"Bearer {_old_token(3 * 24 * 3600)}"})
    assert r.status_code == 200 and not r.headers.getlist("Set-Cookie")


def test_failed_discord_call_keeps_memberships(app, monkeypatch):
    """A failed Discord call must not touch the server list (the login just fails)."""
    import auth
    import discord_api
    from database import SessionLocal
    from models import UserGuild

    def boom(at):
        raise RuntimeError("discord 500")
    monkeypatch.setattr(discord_api, "exchange_code", lambda code, redirect_uri=None: {"access_token": "a"})
    monkeypatch.setattr(discord_api, "get_current_user", lambda at: {"id": str(USER), "username": "u"})
    monkeypatch.setattr(discord_api, "get_user_guilds", boom)
    monkeypatch.setenv("GUILDIZER_ACTIVITY_ENABLED", "1")
    assert app.test_client().post("/auth/activity/token", json={"code": "c"}).status_code == 502
    db = SessionLocal()
    try:
        assert {m.guild_id for m in db.query(UserGuild).filter_by(user_id=USER)} == {GA, GB}
    finally:
        db.close()


def test_left_server_is_still_removed(app):
    import auth
    from database import SessionLocal
    from models import UserGuild
    db = SessionLocal()
    try:
        auth._sync_memberships(db, USER, [{"id": str(GA), "name": "A", "permissions": "32", "owner": False}])
        db.commit()
        assert {m.guild_id for m in db.query(UserGuild).filter_by(user_id=USER)} == {GA}
        # A successful empty reply is authoritative: no access is kept.
        auth._sync_memberships(db, USER, [])
        db.commit()
        assert db.query(UserGuild).filter_by(user_id=USER).count() == 0
    finally:
        db.close()


def test_user_guilds_are_paged(monkeypatch):
    import discord_api
    pages = {None: [{"id": str(i)} for i in range(1, 201)], "200": [{"id": "201"}, {"id": "202"}]}
    calls = []

    class Resp:
        def __init__(self, data):
            self._d = data

        def raise_for_status(self):
            pass

        def json(self):
            return self._d

    def fake_get(url, headers=None, params=None, timeout=None):
        calls.append(params)
        return Resp(pages[(params or {}).get("after")])

    monkeypatch.setattr(discord_api.requests, "get", fake_get)
    out = discord_api.get_user_guilds("tok")
    assert len(out) == 202 and out[-1]["id"] == "202"
    assert calls[0]["limit"] == 200 and calls[1]["after"] == "200"
