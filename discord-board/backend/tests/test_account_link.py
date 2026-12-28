"""Discord servers stay with the Telegizer account (no reconnecting after logout/cookies).
Run from discord-board/backend:  python -m pytest tests/test_account_link.py
Throwaway SQLite database; Discord and the Telegizer API are faked."""
import os
import sys
import tempfile
from datetime import datetime, timedelta

os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "al.db"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

ANA, BOB = 5501, 5502            # Discord user ids
TG_ANA, TG_BOB = 901, 902         # Telegizer user ids
GA, GB = 5510, 5511
TOKENS = {"tg-ana": TG_ANA, "tg-bob": TG_BOB}


@pytest.fixture(scope="module")
def app():
    import app as appmod
    from database import SessionLocal, init_db
    from models import Guild, User, UserGuild
    init_db()
    db = SessionLocal()
    db.add_all([User(id=ANA, username="ana"), User(id=BOB, username="bob")])
    db.add_all([Guild(id=GA, name="Ana's", bot_present=True), Guild(id=GB, name="Bob's", bot_present=True)])
    db.flush()
    db.add_all([UserGuild(user_id=ANA, guild_id=GA, can_manage=True),
                UserGuild(user_id=BOB, guild_id=GB, can_manage=True)])
    db.commit()
    db.close()
    return appmod.create_app()


@pytest.fixture(autouse=True)
def telegizer(monkeypatch):
    import account_link
    from config import Config
    monkeypatch.setattr(Config, "TELEGIZER_API_URL", "https://api.example")
    monkeypatch.setenv("GUILDIZER_ACCOUNT_LINK_ENABLED", "1")
    account_link._cache.clear()

    class Resp:
        def __init__(self, status, data=None):
            self.status_code, self._d = status, data

        def json(self):
            return self._d

    def fake_get(url, headers=None, timeout=None):
        tok = headers["Authorization"].split(" ", 1)[1]
        uid = TOKENS.get(tok)
        return Resp(200, {"user": {"id": uid, "email": f"{uid}@x"}}) if uid else Resp(401, {})
    monkeypatch.setattr(account_link.requests, "get", fake_get)


def _session(uid, fresh=True):
    """fresh=True: a session minted by a real Discord login a moment ago (as after
    "Connect Discord"); False: an ordinary/renewed session."""
    import auth
    return auth._issue_session(uid, auth._user_epoch(uid) or 0, fresh_login=fresh)


def _cookie(c, uid, fresh=True):
    from config import Config
    c.set_cookie(Config.SESSION_COOKIE_NAME, _session(uid, fresh))


def _guild_ids(resp):
    return {g["id"] for g in resp.get_json()["guilds"]}


def test_link_needs_both_logins(app):
    c = app.test_client()
    assert c.post("/auth/telegizer/link", headers={"X-Telegizer-Token": "tg-ana"}).status_code == 401
    _cookie(c, ANA)
    assert c.post("/auth/telegizer/link").status_code == 400
    assert c.post("/auth/telegizer/link", headers={"X-Telegizer-Token": "forged"}).status_code == 400


def test_linked_account_survives_cookie_loss(app):
    c = app.test_client()
    _cookie(c, ANA)
    assert c.post("/auth/telegizer/link", headers={"X-Telegizer-Token": "tg-ana"}).status_code == 200
    fresh = app.test_client()                         # cleared cookies / another browser
    me = fresh.get("/auth/me", headers={"X-Telegizer-Token": "tg-ana"})
    assert me.status_code == 200 and me.get_json()["id"] == str(ANA)
    assert me.get_json()["telegizer_linked"] is True
    assert _guild_ids(fresh.get("/api/guilds", headers={"X-Telegizer-Token": "tg-ana"})) == {str(GA)}


def test_survives_signing_out_of_this_browser(app):
    c = app.test_client()
    _cookie(c, ANA)
    c.post("/auth/telegizer/link", headers={"X-Telegizer-Token": "tg-ana"})
    assert c.post("/auth/signout").status_code == 200        # what a Telegizer logout calls
    fresh = app.test_client()
    assert fresh.get("/auth/me", headers={"X-Telegizer-Token": "tg-ana"}).status_code == 200


def test_link_needs_a_fresh_discord_login(app):
    """A stolen or old session (incl. one renewed by the sliding cookie) can't be linked."""
    c = app.test_client()
    _cookie(c, BOB, fresh=False)
    assert c.post("/auth/telegizer/link", headers={"X-Telegizer-Token": "tg-bob"}).status_code == 403
    import auth
    import time
    real = time.time
    try:
        then = real() - 11 * 60                                   # logged in 11 minutes ago
        time.time = lambda: then
        old = auth._issue_session(BOB, auth._user_epoch(BOB) or 0, fresh_login=True)
    finally:
        time.time = real
    from config import Config
    c.set_cookie(Config.SESSION_COOKIE_NAME, old)
    assert c.post("/auth/telegizer/link", headers={"X-Telegizer-Token": "tg-bob"}).status_code == 403


def test_logout_everywhere_ends_the_link(app):
    c = app.test_client()
    _cookie(c, ANA)
    assert c.post("/auth/telegizer/link", headers={"X-Telegizer-Token": "tg-ana"}).status_code == 200
    assert c.post("/auth/logout").status_code == 200          # revokes every session
    fresh = app.test_client()
    assert fresh.get("/auth/me", headers={"X-Telegizer-Token": "tg-ana"}).status_code == 401
    # connecting again (fresh login) restores it
    again = app.test_client()
    _cookie(again, ANA)
    assert again.post("/auth/telegizer/link", headers={"X-Telegizer-Token": "tg-ana"}).status_code == 200
    assert app.test_client().get("/auth/me", headers={"X-Telegizer-Token": "tg-ana"}).status_code == 200


def test_unlinked_or_invalid_token_gets_nothing(app):
    c = app.test_client()
    assert c.get("/auth/me", headers={"X-Telegizer-Token": "tg-bob"}).status_code == 401   # Bob never linked
    assert c.get("/auth/me", headers={"X-Telegizer-Token": "forged"}).status_code == 401


def test_linked_account_beats_a_leftover_cookie(app):
    """Shared computer: Bob's old Discord cookie must not show Bob's servers to Ana."""
    c = app.test_client()
    _cookie(c, ANA)
    c.post("/auth/telegizer/link", headers={"X-Telegizer-Token": "tg-ana"})
    shared = app.test_client()
    _cookie(shared, BOB)
    me = shared.get("/auth/me", headers={"X-Telegizer-Token": "tg-ana"})
    assert me.get_json()["id"] == str(ANA)


def test_second_discord_account_is_added_and_switchable(app):
    c = app.test_client()
    _cookie(c, BOB)
    assert c.post("/auth/telegizer/link", headers={"X-Telegizer-Token": "tg-ana"}).status_code == 200
    fresh = app.test_client()
    # The newest link is shown by default; the earlier one stays linked and can be picked.
    assert fresh.get("/auth/me", headers={"X-Telegizer-Token": "tg-ana"}).get_json()["id"] == str(BOB)
    picked = fresh.get("/auth/me", headers={"X-Telegizer-Token": "tg-ana", "X-Guildizer-Account": str(ANA)})
    assert picked.get_json()["id"] == str(ANA)
    accounts = fresh.get("/auth/telegizer/accounts", headers={"X-Telegizer-Token": "tg-ana"}).get_json()
    assert [a["id"] for a in accounts["accounts"]] == [str(BOB), str(ANA)] and accounts["multi"] is True
    assert accounts["accounts"][0]["current"] is True
    # Each account lists the Guildizer servers it manages ("who added what").
    assert [g["name"] for g in accounts["accounts"][0]["servers"]] == ["Bob's"]
    assert [g["name"] for g in accounts["accounts"][1]["servers"]] == ["Ana's"]
    # Someone else's Discord account can't be picked with the header.
    other = fresh.get("/auth/me", headers={"X-Telegizer-Token": "tg-bob", "X-Guildizer-Account": str(ANA)})
    assert other.status_code == 401
    # restore for the following tests: Bob's account back on its own, Ana newest on tg-ana
    _cookie(c, BOB)
    c.post("/auth/telegizer/unlink", headers={"X-Telegizer-Token": "tg-ana", "X-Guildizer-Account": str(BOB)})
    _cookie(c, ANA)
    c.post("/auth/telegizer/link", headers={"X-Telegizer-Token": "tg-ana"})


def test_relinking_moves_when_multi_is_off(app, monkeypatch):
    monkeypatch.setenv("GUILDIZER_MULTI_DISCORD_ENABLED", "0")
    c = app.test_client()
    _cookie(c, BOB)
    assert c.post("/auth/telegizer/link", headers={"X-Telegizer-Token": "tg-ana"}).status_code == 200
    accounts = app.test_client().get("/auth/telegizer/accounts", headers={"X-Telegizer-Token": "tg-ana"}).get_json()
    assert [a["id"] for a in accounts["accounts"]] == [str(BOB)]
    c.post("/auth/telegizer/unlink", headers={"X-Telegizer-Token": "tg-ana"})
    _cookie(c, ANA)
    c.post("/auth/telegizer/link", headers={"X-Telegizer-Token": "tg-ana"})


def test_unlink(app):
    c = app.test_client()
    _cookie(c, ANA)
    c.post("/auth/telegizer/link", headers={"X-Telegizer-Token": "tg-ana"})
    assert c.post("/auth/telegizer/unlink", headers={"X-Telegizer-Token": "tg-ana"}).status_code == 200
    fresh = app.test_client()
    assert fresh.get("/auth/me", headers={"X-Telegizer-Token": "tg-ana"}).status_code == 401
    # Unlink also ended Ana's Discord sessions; reconnect (fresh session) and link again.
    relink = app.test_client()
    _cookie(relink, ANA)
    assert relink.post("/auth/telegizer/link", headers={"X-Telegizer-Token": "tg-ana"}).status_code == 200


def test_unlink_all_before_deleting_the_account(app):
    c = app.test_client()
    _cookie(c, BOB)
    c.post("/auth/telegizer/link", headers={"X-Telegizer-Token": "tg-ana"})
    _cookie(c, ANA)
    c.post("/auth/telegizer/link", headers={"X-Telegizer-Token": "tg-ana"})
    accounts = app.test_client().get("/auth/telegizer/accounts", headers={"X-Telegizer-Token": "tg-ana"}).get_json()
    assert len(accounts["accounts"]) == 2
    r = app.test_client().post("/auth/telegizer/unlink", json={"all": True}, headers={"X-Telegizer-Token": "tg-ana"})
    assert r.status_code == 200
    accounts = app.test_client().get("/auth/telegizer/accounts", headers={"X-Telegizer-Token": "tg-ana"}).get_json()
    assert accounts["accounts"] == []
    # restore: Ana linked again on a fresh session, Bob on his own
    relink = app.test_client()
    _cookie(relink, ANA)
    assert relink.post("/auth/telegizer/link", headers={"X-Telegizer-Token": "tg-ana"}).status_code == 200


def test_kill_switch(app, monkeypatch):
    monkeypatch.setenv("GUILDIZER_ACCOUNT_LINK_ENABLED", "0")
    fresh = app.test_client()
    assert fresh.get("/auth/me", headers={"X-Telegizer-Token": "tg-ana"}).status_code == 401
    c = app.test_client()
    _cookie(c, ANA)
    assert c.post("/auth/telegizer/link", headers={"X-Telegizer-Token": "tg-ana"}).status_code == 404


# --- keeping the list honest without reconnecting -------------------------------
def _set_refresh(uid, synced_ago_hours, token="r1"):
    import account_link
    from database import SessionLocal
    from models import User
    db = SessionLocal()
    try:
        u = db.get(User, uid)
        account_link.store_refresh_token(u, token)
        u.guilds_synced_at = datetime.utcnow() - timedelta(hours=synced_ago_hours)
        u.guilds_tried_at = None
        db.commit()
    finally:
        db.close()


def test_stale_list_is_refreshed_from_discord(app, monkeypatch):
    import discord_api
    _set_refresh(ANA, 13)
    seen = {}

    def refresh(tok):
        seen["refresh"] = tok
        return {"access_token": "new-at", "refresh_token": "r2"}
    monkeypatch.setattr(discord_api, "refresh_token", refresh)
    monkeypatch.setattr(discord_api, "get_user_guilds", lambda at: [
        {"id": str(GA), "name": "Ana's", "permissions": "0", "owner": False}])      # lost Manage Server
    r = app.test_client().get("/api/guilds", headers={"X-Telegizer-Token": "tg-ana"})
    assert seen["refresh"] == "r1"
    assert _guild_ids(r) == set()                   # access removed without any reconnect

    import account_link
    from database import SessionLocal
    from models import User
    db = SessionLocal()
    try:
        u = db.get(User, ANA)
        assert account_link.read_refresh_token(u) == "r2"          # rotated token kept
        assert u.refresh_token != "r2"                             # stored encrypted
    finally:
        db.close()


def test_fresh_list_is_not_refetched(app, monkeypatch):
    import discord_api
    _set_refresh(ANA, 1)
    monkeypatch.setattr(discord_api, "refresh_token",
                        lambda tok: (_ for _ in ()).throw(AssertionError("must not call Discord")))
    app.test_client().get("/api/guilds", headers={"X-Telegizer-Token": "tg-ana"})


def test_discord_down_keeps_the_list(app, monkeypatch):
    import discord_api
    from database import SessionLocal
    from models import UserGuild
    db = SessionLocal()
    db.merge(UserGuild(user_id=ANA, guild_id=GA, can_manage=True))
    db.commit()
    db.close()
    _set_refresh(ANA, 13)

    def boom(tok):
        raise discord_api.requests.ConnectionError("down")
    monkeypatch.setattr(discord_api, "refresh_token", boom)
    r = app.test_client().get("/api/guilds", headers={"X-Telegizer-Token": "tg-ana"})
    assert _guild_ids(r) == {str(GA)}


def test_a_failed_server_read_keeps_the_new_token(app, monkeypatch):
    import account_link
    import discord_api
    from database import SessionLocal
    from models import User, UserGuild
    db = SessionLocal()
    db.merge(UserGuild(user_id=ANA, guild_id=GA, can_manage=True))
    db.commit()
    db.close()
    _set_refresh(ANA, 13)

    def limited(at):
        resp = discord_api.requests.Response()
        resp.status_code = 429
        raise discord_api.requests.HTTPError("rate limited", response=resp)
    monkeypatch.setattr(discord_api, "refresh_token", lambda t: {"access_token": "a", "refresh_token": "r2"})
    monkeypatch.setattr(discord_api, "get_user_guilds", limited)
    r = app.test_client().get("/api/guilds", headers={"X-Telegizer-Token": "tg-ana"})
    assert _guild_ids(r) == {str(GA)}
    db = SessionLocal()
    try:
        assert account_link.read_refresh_token(db.get(User, ANA)) == "r2"     # Discord refuses r1 from now on
    finally:
        db.close()


def test_revoked_in_discord_removes_access(app, monkeypatch):
    import account_link
    import discord_api
    from database import SessionLocal
    from models import User, UserGuild
    db = SessionLocal()
    db.merge(UserGuild(user_id=ANA, guild_id=GA, can_manage=True))
    db.commit()
    db.close()
    _set_refresh(ANA, 13)

    def refused(tok):
        resp = discord_api.requests.Response()
        resp.status_code = 400
        raise discord_api.requests.HTTPError("invalid_grant", response=resp)
    monkeypatch.setattr(discord_api, "refresh_token", refused)
    r = app.test_client().get("/api/guilds", headers={"X-Telegizer-Token": "tg-ana"})
    assert _guild_ids(r) == set()
    db = SessionLocal()
    try:
        assert db.get(User, ANA).refresh_token is None
        assert db.query(UserGuild).filter_by(user_id=ANA).count() == 0
    finally:
        db.close()


def test_make_primary_changes_the_default_account(app, monkeypatch):
    import account_link

    class Frozen(datetime):      # every link lands in the same clock tick
        @classmethod
        def utcnow(cls):
            return datetime(2031, 1, 1)
    monkeypatch.setattr(account_link, "datetime", Frozen)
    first = app.test_client()
    _cookie(first, ANA)
    assert first.post("/auth/telegizer/link", headers={"X-Telegizer-Token": "tg-ana"}).status_code == 200
    c = app.test_client()
    _cookie(c, BOB)
    assert c.post("/auth/telegizer/link", headers={"X-Telegizer-Token": "tg-ana"}).status_code == 200
    h = {"X-Telegizer-Token": "tg-ana"}
    fresh = app.test_client()
    assert fresh.get("/auth/me", headers=h).get_json()["id"] == str(BOB)      # newest link
    assert fresh.post("/auth/telegizer/primary", json={"id": str(ANA)}, headers=h).status_code == 200
    assert app.test_client().get("/auth/me", headers=h).get_json()["id"] == str(ANA)
    # Only an account linked to this Telegizer login can be made primary.
    assert fresh.post("/auth/telegizer/primary", json={"id": "999"}, headers=h).status_code == 404
    assert fresh.post("/auth/telegizer/primary", json={"id": str(ANA)},
                      headers={"X-Telegizer-Token": "tg-bob"}).status_code == 404
    # restore: Bob back on his own
    _cookie(c, BOB)
    c.post("/auth/telegizer/unlink", headers={"X-Telegizer-Token": "tg-ana", "X-Guildizer-Account": str(BOB)})
    _cookie(c, ANA)
    c.post("/auth/telegizer/link", headers={"X-Telegizer-Token": "tg-ana"})
