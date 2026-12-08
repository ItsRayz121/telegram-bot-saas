"""Bot access: per-channel permission maths, role position, unticked permissions,
the "create a private log channel" button and the full-access invite.

Run from discord-board/backend:  python -m pytest tests/test_bot_access.py
Throwaway SQLite database; Discord is faked, nothing leaves the machine.
"""
import os
import sys
import tempfile
from urllib.parse import parse_qs, urlparse

os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "access.db"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

import channel_access as ca  # noqa: E402

OWNER, STRANGER, BOT = 77311, 77312, 77399
G = 77310
VIEW, SEND, EMBED, READ = ca.VIEW_CHANNEL, ca.SEND_MESSAGES, ca.EMBED_LINKS, ca.READ_HISTORY
POST = VIEW | SEND | EMBED | READ
LIMITED = None  # filled from discord_api in the fixture

BOT_ROLE, MOD_ROLE, VIP_ROLE, BOOSTER = "61", "62", "63", "64"


def _roles(bot_perms, bot_pos=5):
    return [
        {"id": str(G), "name": "@everyone", "position": 0, "permissions": str(VIEW | SEND | READ)},
        {"id": BOT_ROLE, "name": "Guildizer", "position": bot_pos, "permissions": str(bot_perms), "managed": True},
        {"id": MOD_ROLE, "name": "Mods", "position": 8, "permissions": str(1 << 5)},          # Manage Server
        {"id": VIP_ROLE, "name": "VIP", "position": 3, "permissions": "0"},
        {"id": BOOSTER, "name": "Server Booster", "position": 9, "permissions": "0", "managed": True},
    ]


def _member():
    return {"user": {"id": str(BOT)}, "roles": [BOT_ROLE]}


PUBLIC = {"id": "70", "type": 0, "name": "general", "permission_overwrites": []}
PRIVATE = {"id": "71", "type": 0, "name": "staff", "permission_overwrites": [
    {"id": str(G), "type": 0, "allow": "0", "deny": str(VIEW)}]}
PRIVATE_WITH_BOT = {"id": "72", "type": 0, "name": "reports", "permission_overwrites": [
    {"id": str(G), "type": 0, "allow": "0", "deny": str(VIEW)},
    {"id": BOT_ROLE, "type": 0, "allow": str(VIEW | SEND), "deny": "0"}]}
NO_EMBED = {"id": "73", "type": 0, "name": "quiet", "permission_overwrites": [
    {"id": str(G), "type": 0, "allow": "0", "deny": str(EMBED)}]}
MEMBER_DENY = {"id": "74", "type": 0, "name": "muted", "permission_overwrites": [
    {"id": BOT_ROLE, "type": 0, "allow": str(SEND), "deny": "0"},
    {"id": str(BOT), "type": 1, "allow": "0", "deny": str(SEND)}]}
VOICE = {"id": "75", "type": 2, "name": "vc", "permission_overwrites": []}
CHANNELS = [PUBLIC, PRIVATE, PRIVATE_WITH_BOT, NO_EMBED, MEMBER_DENY, VOICE]


# ── Permission maths ─────────────────────────────────────────────────────────

def _summary(bot_perms, **kw):
    return ca.summarize(G, CHANNELS, _roles(bot_perms, **kw), _member(), BOT)


def test_limited_bot_sees_public_but_not_private_channels():
    import discord_api
    s = _summary(discord_api.bot_invite_permissions())
    ch = s["channels"]
    assert s["admin"] is False and s["missing_guild"] == []
    assert ch["70"]["missing"] == []                                   # public: fine
    assert ch["71"]["missing"] == ["View Channel", "Send Messages", "Embed Links", "Read Message History"]
    assert ch["72"]["missing"] == []                                   # private, bot role added
    assert "75" not in ch                                              # voice channels skipped


def test_overwrite_order_matches_discord():
    import discord_api
    ch = _summary(discord_api.bot_invite_permissions())["channels"]
    assert ch["73"]["missing"] == ["Embed Links"]                      # @everyone deny applies to the bot
    assert ch["74"]["missing"] == ["Send Messages"]                    # member deny beats role allow


def test_administrator_reaches_every_channel():
    s = _summary(ca.ADMINISTRATOR)
    assert s["admin"] is True and s["missing_guild"] == []
    assert all(not c["missing"] for c in s["channels"].values())


def test_roles_above_the_bot_skip_staff_and_integration_roles():
    # Mods (Manage Server, 8) and Server Booster (managed, 9) sit above the bot on purpose.
    assert _summary(ca.ADMINISTRATOR, bot_pos=5)["roles_above"] == {"count": 0, "names": []}
    s = _summary(ca.ADMINISTRATOR, bot_pos=2)
    assert s["roles_above"] == {"count": 1, "names": ["VIP"]}        # a member role above it does count


def test_unticked_permissions_are_reported():
    import discord_api
    perms = discord_api.bot_invite_permissions() & ~(1 << 28) & ~(1 << 40)   # no Manage Roles, no timeouts
    names = [m["name"] for m in _summary(perms)["missing_guild"]]
    assert names == ["Manage Roles", "Moderate Members"]


def test_everyone_can_view():
    roles = _roles(0)
    assert ca.everyone_can_view(PUBLIC, G, roles) is True
    assert ca.everyone_can_view(PRIVATE, G, roles) is False


# ── API ──────────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def world():
    import app as appmod
    import auth
    from config import Config
    from database import SessionLocal, init_db
    from models import Guild, User, UserGuild
    init_db()
    db = SessionLocal()
    db.add_all([User(id=OWNER, username="o"), User(id=STRANGER, username="s")])
    db.flush()
    db.add(Guild(id=G, name="Access", owner_id=OWNER, plan="free"))
    db.flush()
    db.add(UserGuild(user_id=OWNER, guild_id=G, can_manage=True, is_owner=True))
    db.commit()
    db.close()

    def client_for(uid):
        c = appmod.app.test_client()
        c.set_cookie(Config.SESSION_COOKIE_NAME, auth._issue_session(uid))
        return c
    return {OWNER: client_for(OWNER), STRANGER: client_for(STRANGER)}


@pytest.fixture()
def discord(monkeypatch):
    import discord_api
    import team_direct
    from models import Guild
    state = {"channels": [dict(c) for c in CHANNELS], "perms": discord_api.bot_invite_permissions(),
             "created": [], "fail": None}
    monkeypatch.setattr(Guild, "is_served", property(lambda self: True), raising=False)
    monkeypatch.setattr(team_direct, "bot_token_for", lambda db, guild: "tok")
    monkeypatch.setattr(discord_api, "get_self_id", lambda token=None: BOT)
    ca._SELF_IDS.clear()
    monkeypatch.setattr(discord_api, "get_guild_channels", lambda gid, token=None: state["channels"])
    monkeypatch.setattr(discord_api, "get_guild_roles", lambda gid, token=None: _roles(state["perms"]))
    monkeypatch.setattr(discord_api, "get_member", lambda gid, uid, token=None: _member())

    def create(gid, name, overwrites, topic=None, reason=None, token=None):
        state.setdefault("attempts", []).append(len(overwrites))
        if state.get("fail_staff") and len(overwrites) > 2:
            state["fail"], state["fail_staff"] = None, False
            import requests
            err = requests.HTTPError("staff role refused")
            err.response = type("R", (), {"status_code": 403})()
            raise err
        if state["fail"]:
            import requests
            err = requests.HTTPError("nope")
            err.response = type("R", (), {"status_code": state["fail"]})()
            raise err
        ch = {"id": str(900 + len(state["created"])), "type": 0, "name": name,
              "position": 12, "permission_overwrites": overwrites}
        state["created"].append(ch)
        state["channels"].append(ch)
        return ch
    monkeypatch.setattr(discord_api, "create_text_channel", create)
    return state


def test_bot_access_endpoint(world, discord):
    r = world[OWNER].get("/api/guilds/%d/bot-access" % G)
    assert r.status_code == 200
    d = r.get_json()
    assert d["admin"] is False and d["private_log_channel"] is True
    assert d["channels"]["71"]["missing"] and not d["channels"]["70"]["missing"]
    assert d["roles_above"]["count"] == 0                              # only staff / integration roles above
    assert world[STRANGER].get("/api/guilds/%d/bot-access" % G).status_code == 403


def test_bot_access_when_discord_is_down(world, discord, monkeypatch):
    import discord_api
    monkeypatch.setattr(discord_api, "get_guild_roles", lambda *a, **k: (_ for _ in ()).throw(RuntimeError()))
    assert world[OWNER].get("/api/guilds/%d/bot-access" % G).status_code == 502


def test_log_channel_check_reports_what_the_bot_lacks(world, discord):
    chk = "/api/guilds/%d/log-channel/check" % G
    d = world[OWNER].post(chk, json={"channel_id": "71"}).get_json()
    assert d["public"] is False and d["bot"]["missing"][0] == "View Channel"
    assert world[OWNER].post(chk, json={"channel_id": "72"}).get_json()["bot"]["missing"] == []


def test_create_private_log_channel(world, discord):
    from database import SessionLocal
    from models import Channel, ModerationSettings, ProtectionEvent
    url = "/api/guilds/%d/log-channel/create" % G
    r = world[OWNER].post(url, json={"section": "mod_log"})
    assert r.status_code == 201, r.get_json()
    d = r.get_json()
    assert d["created"] is True and d["channel"]["name"] == "guildizer-mod-log"
    ow = {o["id"]: o for o in discord["created"][0]["permission_overwrites"]}
    assert int(ow[str(G)]["deny"]) & VIEW                              # hidden from @everyone
    assert int(ow[str(BOT)]["allow"]) & POST == POST                   # the bot can post
    assert int(ow[MOD_ROLE]["allow"]) & VIEW                           # staff can read
    assert BOOSTER not in ow and VIP_ROLE not in ow                    # nobody else
    db = SessionLocal()
    row = db.get(ModerationSettings, G)
    assert row.extra["mod_log"] == {"enabled": True, "channel_id": d["channel"]["id"]}
    assert db.get(Channel, int(d["channel"]["id"])) is not None        # in the pickers without resync
    assert db.query(ProtectionEvent).filter_by(guild_id=G, action="channel_created").count() == 1
    db.close()
    # A second click reuses it.
    again = world[OWNER].post(url, json={"section": "mod_log"})
    assert again.status_code == 200 and again.get_json()["created"] is False
    assert again.get_json()["channel"]["id"] == d["channel"]["id"] and len(discord["created"]) == 1


def test_create_refuses_without_manage_channels(world, discord):
    discord["perms"] &= ~(1 << 4)
    r = world[OWNER].post("/api/guilds/%d/log-channel/create" % G, json={"section": "admin_alerts"})
    assert r.status_code == 409 and r.get_json() == {"error": "missing_permission", "missing": ["Manage Channels"]}
    assert discord["created"] == []


def test_create_reports_discord_refusal(world, discord):
    discord["fail"] = 403
    r = world[OWNER].post("/api/guilds/%d/log-channel/create" % G, json={"section": "admin_alerts"})
    assert r.status_code == 502 and r.get_json()["error"] == "missing_permission"


def test_create_retries_without_staff_roles_when_refused(world, discord):
    discord["fail_staff"] = True
    r = world[OWNER].post("/api/guilds/%d/log-channel/create" % G, json={"section": "admin_alerts"})
    assert r.status_code == 201 and r.get_json()["channel"]["name"] == "guildizer-alerts"
    assert discord["attempts"] == [3, 2]                               # with Mods, then @everyone + bot only
    ow = {o["id"] for o in discord["created"][0]["permission_overwrites"]}
    assert ow == {str(G), str(BOT)}
    assert r.get_json()["staff_roles_skipped"] == ["Mods"]             # the owner is told who to add


def test_public_channel_with_the_same_name_is_never_reused(world, discord):
    discord["channels"].append({"id": "80", "type": 0, "name": "guildizer-mod-log", "permission_overwrites": []})
    r = world[OWNER].post("/api/guilds/%d/log-channel/create" % G, json={"section": "mod_log"})
    assert r.status_code == 201 and r.get_json()["channel"]["id"] != "80"
    assert len(discord["created"]) == 1


def test_overwrite_only_grants_what_the_bot_has(world, discord):
    discord["perms"] &= ~ca.ATTACH_FILES                               # unticked on the add screen
    r = world[OWNER].post("/api/guilds/%d/log-channel/create" % G, json={"section": "admin_alerts"})
    assert r.status_code == 201
    bot_ow = next(o for o in discord["created"][0]["permission_overwrites"] if o["id"] == str(BOT))
    assert not int(bot_ow["allow"]) & ca.ATTACH_FILES and int(bot_ow["allow"]) & POST == POST


def test_create_refuses_when_the_bot_cannot_post_at_all(world, discord):
    discord["perms"] &= ~EMBED
    r = world[OWNER].post("/api/guilds/%d/log-channel/create" % G, json={"section": "admin_alerts"})
    assert r.status_code == 409 and r.get_json()["missing"] == ["Embed Links"]
    assert discord["created"] == []


def test_create_guards(world, discord, monkeypatch):
    url = "/api/guilds/%d/log-channel/create" % G
    assert world[OWNER].post(url, json={"section": "warnings"}).status_code == 400
    assert world[STRANGER].post(url, json={"section": "mod_log"}).status_code == 403
    monkeypatch.setenv("GUILDIZER_PRIVATE_LOG_CHANNEL_ENABLED", "0")
    assert world[OWNER].post(url, json={"section": "admin_alerts"}).status_code == 404
    assert discord["created"] == []


# ── Full-access invite ───────────────────────────────────────────────────────

def _invite_perms(client, query=""):
    resp = client.get("/auth/discord/add" + query)
    assert resp.status_code == 302
    return int(parse_qs(urlparse(resp.headers["Location"]).query)["permissions"][0])


def test_full_access_invite(world, monkeypatch):
    import discord_api
    from config import Config
    monkeypatch.setattr(Config, "DISCORD_CLIENT_ID", "123")
    c = world[OWNER]
    limited = discord_api.bot_invite_permissions()
    assert not limited & ca.ADMINISTRATOR
    assert _invite_perms(c, "?access=limited") == limited
    full = _invite_perms(c, "?access=full")
    assert full & ca.ADMINISTRATOR and full & limited == limited        # unticking Admin keeps the rest
    assert _invite_perms(c) == full                                     # Administrator is the default
    monkeypatch.setenv("GUILDIZER_FULL_ACCESS_INVITE_ENABLED", "0")
    assert _invite_perms(c, "?access=full") == limited
    assert _invite_perms(c) == limited
