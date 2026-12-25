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
    import admin
    monkeypatch.setattr(admin, "telegizer_token_tier", lambda: "enterprise")
    rows = {x["id"]: x for x in client.get("/api/guilds").get_json()["guilds"]}
    assert rows[str(OFF)]["plan"] == "enterprise" and rows[str(OFF)]["is_pro"] is True
    assert client.get("/api/custom-bots").get_json()["plan"] in ("enterprise", "free", "pro")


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
