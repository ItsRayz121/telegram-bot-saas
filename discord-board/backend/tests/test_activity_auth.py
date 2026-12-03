"""Login from inside Discord (Activity): code -> session token -> Bearer header.
Run from discord-board/backend:  python -m pytest tests/test_activity_auth.py
Throwaway SQLite database; Discord is never contacted (discord_api is faked)."""
import os
import sys
import tempfile

os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "aa.db"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

USER = 7701
G_ADMIN, G_MEMBER = 7710, 7711
MANAGE_GUILD = 1 << 5


@pytest.fixture(scope="module")
def client():
    import app as appmod
    from database import init_db
    init_db()
    return appmod.create_app().test_client()


@pytest.fixture
def fake_discord(monkeypatch):
    import discord_api
    from config import Config
    calls = {}

    def exchange(code, redirect_uri="__default__"):
        calls["code"], calls["redirect_uri"] = code, redirect_uri
        if code == "bad":
            raise RuntimeError("invalid_grant")
        return {"access_token": "discord-at", "refresh_token": "r"}

    monkeypatch.setattr(discord_api, "exchange_code", exchange)
    monkeypatch.setattr(discord_api, "get_current_user",
                        lambda at: {"id": str(USER), "username": "ana", "global_name": "Ana", "avatar": None})
    monkeypatch.setattr(discord_api, "get_user_guilds", lambda at: [
        {"id": str(G_ADMIN), "name": "Mine", "icon": None, "permissions": str(MANAGE_GUILD), "owner": False},
        {"id": str(G_MEMBER), "name": "Theirs", "icon": None, "permissions": "0", "owner": False},
    ])
    monkeypatch.setattr(Config, "DISCORD_CLIENT_ID", "123456")
    monkeypatch.setenv("GUILDIZER_ACTIVITY_ENABLED", "1")
    return calls


def test_switch_off_is_404(client, fake_discord, monkeypatch):
    monkeypatch.setenv("GUILDIZER_ACTIVITY_ENABLED", "0")
    assert client.post("/auth/activity/token", json={"code": "c"}).status_code == 404


def test_missing_code_is_400(client, fake_discord):
    r = client.post("/auth/activity/token", json={})
    assert r.status_code == 400 and r.get_json()["error"] == "missing_code"


def test_failed_exchange_is_502(client, fake_discord):
    r = client.post("/auth/activity/token", json={"code": "bad"})
    assert r.status_code == 502 and r.get_json()["error"] == "oauth_failed"


def test_code_exchange_issues_bearer_session(client, fake_discord):
    r = client.post("/auth/activity/token", json={"code": "abc"})
    assert r.status_code == 200
    body = r.get_json()
    assert body["access_token"] == "discord-at" and body["session"]
    assert body["user"]["id"] == str(USER)
    # Activity's authorize has no redirect_uri, so the exchange must not send one.
    assert fake_discord == {"code": "abc", "redirect_uri": None}
    # No cookie: the Activity iframe keeps the token in memory.
    assert "Set-Cookie" not in r.headers

    me = client.get("/auth/me", headers={"Authorization": f"Bearer {body['session']}"})
    assert me.status_code == 200 and me.get_json()["id"] == str(USER)


def test_memberships_synced(client, fake_discord):
    client.post("/auth/activity/token", json={"code": "abc"})
    from database import SessionLocal
    from models import UserGuild
    db = SessionLocal()
    try:
        rows = {m.guild_id: m.can_manage for m in db.query(UserGuild).filter_by(user_id=USER)}
    finally:
        db.close()
    assert rows == {G_ADMIN: True, G_MEMBER: False}


def test_access_token_never_stored_refresh_token_encrypted(client, fake_discord):
    client.post("/auth/activity/token", json={"code": "abc"})
    from database import SessionLocal
    from models import User
    db = SessionLocal()
    try:
        u = db.get(User, USER)
        # The access token is never stored; the refresh token only encrypted.
        assert u.access_token is None
        assert u.refresh_token and u.refresh_token != "r"
        import account_link
        assert account_link.read_refresh_token(u) == "r"
    finally:
        db.close()


def test_revoked_bearer_is_401(client, fake_discord):
    session = client.post("/auth/activity/token", json={"code": "abc"}).get_json()["session"]
    auth = {"Authorization": f"Bearer {session}"}
    assert client.post("/auth/logout", headers=auth).status_code == 200
    assert client.get("/auth/me", headers=auth).status_code == 401


def test_garbage_bearer_is_401(client):
    assert client.get("/auth/me", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_activity_origin_allowed_other_origins_rejected(client, fake_discord):
    ok = client.post("/auth/activity/token", json={"code": "abc"},
                     headers={"Origin": "https://123456.discordsays.com"})
    assert ok.status_code == 200
    evil = client.post("/auth/activity/token", json={"code": "abc"},
                       headers={"Origin": "https://123456.discordsays.com.evil.com"})
    assert evil.status_code == 403
    other_app = client.post("/auth/activity/token", json={"code": "abc"},
                            headers={"Origin": "https://999.discordsays.com"})
    assert other_app.status_code == 403
