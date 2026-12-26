"""One plan everywhere: servers show and use the plan that really applies, the admin server
list covers custom-bot servers, and links never fall back to localhost on Railway."""
import os
import subprocess
import sys

import pytest

from test_campaign_workspace import OWNER, client  # noqa: F401

OFF, CUST, NONE_, PAYER, OTHER = 9_770_001, 9_770_002, 9_770_003, 9_770_010, 9_770_011
BOT = 9_770


@pytest.fixture(scope="module", autouse=True)
def seed(client):  # noqa: F811
    from database import SessionLocal
    from models import CustomBot, Guild, User, UserGuild
    db = SessionLocal()
    db.add_all([User(id=PAYER, username="payer"), User(id=OTHER, username="other")])
    db.flush()
    db.add(CustomBot(id=BOT, owner_user_id=PAYER, application_id=1, bot_user_id=BOT, bot_username="ElyonBot",
                     token_encrypted="x"))
    db.flush()
    db.add_all([Guild(id=OFF, name="ZZ official", owner_id=PAYER, bot_present=True, member_count=3),
                Guild(id=CUST, name="ZZ custom", owner_id=PAYER, bot_present=False, custom_bot_id=BOT, member_count=2),
                Guild(id=NONE_, name="ZZ nobot", owner_id=OTHER, bot_present=False, member_count=9_999_999)])
    db.flush()
    for gid in (OFF, CUST, NONE_):
        db.add(UserGuild(user_id=OWNER, guild_id=gid, can_manage=True))
    db.commit()
    db.close()
    SessionLocal.remove()


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    import plan_limits
    plan_limits._owner_cache.clear()
    monkeypatch.delenv("GUILDIZER_ACCOUNT_PLAN_ENABLED", raising=False)


def _db():
    from database import SessionLocal
    return SessionLocal()


def test_owner_with_a_telegizer_plan_is_pro_in_the_bot(monkeypatch):
    import account_link
    import dm_support
    import plan_limits
    from models import Guild
    calls = []
    monkeypatch.setattr(account_link, "linked_for_discord", lambda db, uid: 5 if uid == PAYER else None)
    monkeypatch.setattr(dm_support, "fetch_account", lambda tg: calls.append(tg) or {"plan": "enterprise"})
    db = _db()
    try:
        assert plan_limits.guild_pro(db, db.get(Guild, OFF)) and plan_limits.guild_pro(db, db.get(Guild, CUST))
        assert calls == [5]                                        # asked once, then cached
        assert not plan_limits.guild_pro(db, db.get(Guild, NONE_))
        monkeypatch.setenv("GUILDIZER_ACCOUNT_PLAN_ENABLED", "0")
        assert not plan_limits.guild_pro(db, db.get(Guild, OFF))
    finally:
        db.close()


def test_server_list_shows_the_real_plan_name(client, monkeypatch):  # noqa: F811
    import account_link
    import admin
    import dm_support
    import plan_limits
    from models import Guild
    rows = lambda: {x["id"]: x for x in client.get("/api/guilds").get_json()["guilds"]}
    monkeypatch.setattr(admin, "telegizer_token_tier", lambda: "enterprise")
    # A paid manager's own plan does not make someone else's free server paid: the bot,
    # which goes by the owner, would not honour it.
    assert rows()[str(OFF)]["plan"] == "free" and rows()[str(OFF)]["is_pro"] is False
    assert client.get(f"/api/guilds/{OFF}/billing").get_json()["is_pro"] is False
    # The owner pays: everyone who manages the server sees the plan's own name.
    plan_limits._owner_cache.clear()
    monkeypatch.setattr(admin, "telegizer_token_tier", lambda: None)
    monkeypatch.setattr(account_link, "linked_for_discord", lambda db, uid: 5 if uid == PAYER else None)
    monkeypatch.setattr(dm_support, "fetch_account", lambda tg: {"plan": "enterprise"})
    assert rows()[str(OFF)]["plan"] == "enterprise" and rows()[str(OFF)]["is_pro"] is True
    b = client.get(f"/api/guilds/{OFF}/billing").get_json()
    assert b["plan"] == "enterprise" and b["is_pro"] is True
    # The bot's own jobs (nobody signed in) get the paid limits too.
    db = _db()
    try:
        assert plan_limits.plan_of(db, OFF) == "pro" and plan_limits.plan_of(db, NONE_) == "free"
    finally:
        db.close()
    # The owner is the one signed in: their login is enough.
    plan_limits._owner_cache.clear()
    monkeypatch.setattr(account_link, "linked_for_discord", lambda db, uid: None)
    monkeypatch.setattr(admin, "telegizer_token_tier", lambda: "business")
    db = _db()
    try:
        g_ = db.get(Guild, OFF)
        g_.owner_id = OWNER
        db.commit()
        assert rows()[str(OFF)]["plan"] == "business"
    finally:
        db.get(Guild, OFF).owner_id = PAYER
        db.commit()
        db.close()
    assert client.get("/api/custom-bots").get_json()["plan"] in ("enterprise", "free", "pro")


def test_admin_shows_the_owners_plan(client, monkeypatch):  # noqa: F811
    from datetime import datetime, timedelta

    import account_link
    import admin
    import dm_support
    from models import User
    monkeypatch.setattr(admin, "is_admin", lambda uid: True)
    monkeypatch.setattr(admin, "telegizer_token_tier", lambda: None)
    monkeypatch.setattr(account_link, "linked_for_discord", lambda db, uid: 5 if uid == PAYER else None)
    monkeypatch.setattr(dm_support, "fetch_account", lambda tg: {"plan": "enterprise"})
    db = _db()
    try:
        db.get(User, PAYER).unified_pro_until = datetime.utcnow() + timedelta(days=3)
        db.commit()
        row = {x["id"]: x for x in client.get("/api/admin/guilds").get_json()["guilds"]}[str(OFF)]
        assert row["shown_plan"] == "enterprise" and row["plan"] == "free"
        assert client.get(f"/api/admin/guilds/{OFF}").get_json()["guild"]["shown_plan"] == "enterprise"
        m = client.get(f"/api/admin/users/{OWNER}").get_json()["memberships"]
        assert {x["guild_id"]: x["plan"] for x in m}[str(OFF)] == "enterprise"
        b = client.get(f"/api/admin/custom-bots/{BOT}").get_json()
        assert b["linked_guilds"][0]["plan"] == "enterprise"
    finally:
        db.get(User, PAYER).unified_pro_until = None
        db.commit()
        db.close()


def test_admin_servers_include_custom_bots(client, monkeypatch):  # noqa: F811
    import admin
    monkeypatch.setattr(admin, "is_admin", lambda uid: True)
    r = client.get("/api/admin/guilds").get_json()
    rows = {x["id"]: x for x in r["guilds"]}
    assert str(OFF) in rows and str(NONE_) not in rows
    assert rows[str(CUST)]["bot_name"] == "ElyonBot" and rows[str(OFF)]["bot_name"] is None
    ids = lambda q: {x["id"] for x in client.get(f"/api/admin/guilds?{q}").get_json()["guilds"]}
    assert str(CUST) in ids("bot=custom") and str(OFF) not in ids("bot=custom")
    assert str(CUST) not in ids("bot=official") and str(NONE_) in ids("bot=none")
    assert ids(f"q={CUST}") == {str(CUST)} and ids("q=zz%20off") == {str(OFF)}
    d = client.get(f"/api/admin/guilds/{CUST}").get_json()
    assert d["guild"]["bot_name"] == "ElyonBot" and d["activity"]["events_7d"] == 0


def test_backend_url_is_never_localhost_on_railway():
    code = "from config import Config; print(Config.BACKEND_URL, Config.DISCORD_REDIRECT_URI)"
    env = {k: v for k, v in os.environ.items() if k not in ("BACKEND_URL", "DISCORD_REDIRECT_URI")}
    env.update(BACKEND_URL="", DISCORD_REDIRECT_URI="", RAILWAY_ENVIRONMENT_ID="x")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env,
                         cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))).stdout
    assert "https://guild-api.telegizer.com" in out and "localhost" not in out


def test_custom_bot_owners_plan_covers_the_servers_it_runs(client, monkeypatch):  # noqa: F811
    """A paid person's custom bot in a server someone else owns: that server is paid too.
    Their official-bot servers and other people's servers are not."""
    import account_link
    import admin
    import dm_support
    import plan_limits
    from models import Guild
    monkeypatch.setattr(admin, "telegizer_token_tier", lambda: None)
    monkeypatch.setattr(account_link, "linked_for_discord", lambda db, uid: 5 if uid == PAYER else None)
    monkeypatch.setattr(dm_support, "fetch_account", lambda tg: {"plan": "enterprise"})
    db = _db()
    try:
        for gid in (OFF, CUST):
            db.get(Guild, gid).owner_id = OTHER
        db.commit()
        b = client.get(f"/api/guilds/{CUST}/billing").get_json()
        assert b["plan"] == "enterprise" and b["is_pro"] and b["via_account"]
        assert {"label": "Active campaigns", "free": 1, "pro": 10} in b["compare"]
        assert plan_limits.plan_of(db, CUST) == "pro"
        assert plan_limits.shown_plan(db, db.get(Guild, OFF)) == "free"
        guilds = [db.get(Guild, g_) for g_ in (OFF, CUST)]
        from datetime import datetime, timedelta
        from models import User
        db.get(User, PAYER).unified_pro_until = datetime.utcnow() + timedelta(days=1)
        db.commit()
        assert plan_limits.shown_plans(db, guilds) == {OFF: "free", CUST: "enterprise"}
        monkeypatch.setenv("GUILDIZER_BOT_OWNER_PLAN_ENABLED", "0")
        assert plan_limits.shown_plan(db, db.get(Guild, CUST)) == "free"
        assert plan_limits.shown_plans(db, guilds)[CUST] == "free"
    finally:
        for gid in (OFF, CUST):
            db.get(Guild, gid).owner_id = PAYER
        db.get(User, PAYER).unified_pro_until = None
        db.commit()
        db.close()
