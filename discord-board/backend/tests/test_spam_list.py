"""Guildizer-wide spam list (spam_list.py): signals from separate owners, reports, vouches,
admin review, auto-ban on join and the dashboard."""
import os
import sys
import tempfile

os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "sl.db"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

import spam_list  # noqa: E402

OWNERS = (6731, 6732, 6733, 6734)            # four owners, one server each
MANAGER = 6735
GUILDS = (6741, 6742, 6743, 6744)
SPAMMER = 670000000000000001                 # an 18-digit Discord id
OTHER = 670000000000000002


@pytest.fixture(scope="module")
def app():
    import app as appmod
    from database import SessionLocal, init_db
    from models import Guild, Member, User, UserGuild
    init_db()
    db = SessionLocal()
    db.add_all([User(id=u, username=f"u{u}") for u in (*OWNERS, MANAGER)])
    db.flush()
    for o, gid in zip(OWNERS, GUILDS):
        db.add(Guild(id=gid, name=f"Server {gid}", owner_id=o, bot_present=True))
        db.flush()
        db.add(UserGuild(user_id=o, guild_id=gid, is_owner=True, can_manage=True))
    db.add(UserGuild(user_id=MANAGER, guild_id=GUILDS[0], is_owner=False, can_manage=True))
    db.add(Member(guild_id=GUILDS[0], user_id=SPAMMER, username="spammer"))
    db.add(Member(guild_id=GUILDS[3], user_id=SPAMMER, username="spammer"))
    db.commit()
    db.close()
    SessionLocal.remove()
    return appmod.create_app()


@pytest.fixture(autouse=True)
def env(app, monkeypatch):
    import auth
    from config import Config
    from database import SessionLocal
    from models import GuildSettings, SpamListEntry, SpamSignal
    db = SessionLocal()
    db.query(SpamSignal).delete()
    db.query(SpamListEntry).delete()
    for gid in GUILDS:
        row = db.get(GuildSettings, gid)
        if row is not None:
            row.extra = {}
    db.commit()
    db.close()
    SessionLocal.remove()
    monkeypatch.delenv("SPAM_LIST_ENABLED", raising=False)
    monkeypatch.delenv("SPAM_LIST_MIN_OWNERS", raising=False)

    def client(uid):
        c = app.test_client()
        c.set_cookie(Config.SESSION_COOKIE_NAME, auth._issue_session(uid))
        return c
    return {u: client(u) for u in (*OWNERS, MANAGER)}


def url(gid=GUILDS[0], tail=""):
    return f"/api/guilds/{gid}/spam-list{tail}"


def status():
    from database import SessionLocal
    db = SessionLocal()
    try:
        e = spam_list.find(db, SPAMMER)
        return e.status if e else None
    finally:
        db.close()
        SessionLocal.remove()


def test_spam_reasons():
    assert spam_list.spam_kind("AutoMod: scam links") == "automod"
    assert spam_list.spam_kind("spamming invites") == "admin"
    assert spam_list.spam_kind("rude to staff") is None
    assert spam_list.spam_kind("Guildizer spam list (confirmed)") is None     # our own bans never count


def test_three_separate_owners_make_a_suspect_and_an_unban_takes_it_back():
    for gid in GUILDS[:2]:
        spam_list.record_ban(gid, SPAMMER, "spammer", "AutoMod: spam")
    assert status() is None
    spam_list.record_ban(GUILDS[0], SPAMMER, "spammer", "spam again")          # the same owner counts once
    assert status() is None
    assert spam_list.record_ban(GUILDS[2], SPAMMER, "spammer", "crypto spam") == "suspected"
    spam_list.withdraw(GUILDS[2], SPAMMER)
    assert status() is None


def test_server_that_opted_out_sends_nothing(env):
    assert env[OWNERS[1]].put(url(GUILDS[1], "/settings"), json={"enabled": False}).status_code == 200
    for gid in GUILDS[:3]:
        spam_list.record_ban(gid, SPAMMER, "spammer", "spam")
    assert status() is None


def test_report_then_admin_confirms_and_auto_ban_on_join(env, monkeypatch):
    r = env[OWNERS[0]].post(url(tail="/report"), json={"user_id": str(SPAMMER), "note": "DM scam links"})
    assert r.status_code == 201 and status() == "reported"
    from database import SessionLocal
    db = SessionLocal()
    entry = spam_list.find(db, SPAMMER)
    spam_list.decide(db, entry.id, True, 1, "seen it")
    db.close()
    SessionLocal.remove()
    assert spam_list.join_verdict(GUILDS[1], SPAMMER, "spammer")[0] == "note"   # auto-ban is off by default
    env[OWNERS[1]].put(url(GUILDS[1], "/settings"), json={"enabled": True, "auto_ban": True})
    assert spam_list.join_verdict(GUILDS[1], SPAMMER, "spammer")[0] == "ban"
    monkeypatch.setenv("SPAM_LIST_ENABLED", "0")
    assert spam_list.join_verdict(GUILDS[1], SPAMMER, "spammer")[0] is None


def test_vouch_stops_auto_ban_in_that_server_only(env):
    for gid in GUILDS[:3]:
        spam_list.record_ban(gid, SPAMMER, "spammer", "spam")
    from database import SessionLocal
    db = SessionLocal()
    entry = spam_list.find(db, SPAMMER)
    spam_list.decide(db, entry.id, True, 1)
    eid = entry.id
    db.close()
    SessionLocal.remove()
    for gid, o in ((GUILDS[0], OWNERS[0]), (GUILDS[3], OWNERS[3])):
        env[o].put(url(gid, "/settings"), json={"enabled": True, "auto_ban": True})
    assert env[OWNERS[3]].post(url(GUILDS[3], f"/{eid}/vouch"), json={}).status_code == 200
    assert spam_list.join_verdict(GUILDS[3], SPAMMER, "spammer")[0] == "note"
    assert spam_list.join_verdict(GUILDS[0], SPAMMER, "spammer")[0] == "ban"
    assert status() == "confirmed"                                              # a vouch never clears the list


def test_dashboard_shows_flagged_members_and_only_the_owner_switches(env):
    for gid in GUILDS[:3]:
        spam_list.record_ban(gid, SPAMMER, "spammer", "spam")
    data = env[MANAGER].get(url()).get_json()
    assert data["is_owner"] is False and data["taking_part"] is True
    assert [f["user_id"] for f in data["flagged"]] == [str(SPAMMER)] and data["flagged"][0]["your_mark"] == "admin"
    assert env[MANAGER].put(url(tail="/settings"), json={"enabled": False}).status_code == 403
    assert env[OWNERS[0]].get(url()).get_json()["is_owner"] is True
    r = env[OWNERS[0]].post(url(tail="/report"), json={"user_id": "123", "note": "spam spam"})
    assert r.status_code == 400


def test_ban_here_bans_through_discord(env, monkeypatch):
    import discord_api
    calls = []
    monkeypatch.setattr(discord_api, "ban_member", lambda gid, uid, reason=None, token=None, **k: calls.append((gid, uid, reason)))
    for gid in GUILDS[:3]:
        spam_list.record_ban(gid, SPAMMER, "spammer", "spam")
    eid = env[OWNERS[0]].get(url()).get_json()["flagged"][0]["id"]
    assert env[MANAGER].post(url(tail=f"/{eid}/ban")).status_code == 200
    assert calls == [(GUILDS[0], SPAMMER, "Guildizer spam list (suspected)")]
    assert status() == "suspected"                                              # not a new signal


def test_a_server_acts_only_on_its_own_members_and_never_sees_review_notes(env, monkeypatch):
    import discord_api
    monkeypatch.setattr(discord_api, "ban_member", lambda *a, **k: None)
    for gid in GUILDS[:3]:
        spam_list.record_ban(gid, SPAMMER, "spammer", "spam")
    from database import SessionLocal
    db = SessionLocal()
    entry = spam_list.find(db, SPAMMER)
    spam_list.decide(db, entry.id, True, 1, "private: seen in the abuse queue")
    eid = entry.id
    db.close()
    SessionLocal.remove()
    env[OWNERS[2]].put(url(GUILDS[2], "/settings"), json={"enabled": True})      # SPAMMER isn't a member there
    assert env[OWNERS[2]].post(url(GUILDS[2], f"/{eid}/ban")).status_code == 404
    assert env[OWNERS[2]].post(url(GUILDS[2], f"/{eid}/vouch"), json={}).status_code == 404
    env[OWNERS[3]].put(url(GUILDS[3], "/settings"), json={"enabled": False})
    assert env[OWNERS[3]].post(url(GUILDS[3], f"/{eid}/ban")).status_code == 409   # not taking part
    flagged = env[MANAGER].get(url()).get_json()["flagged"]
    assert flagged and "review_note" not in flagged[0]
    banned = env[MANAGER].post(url(tail=f"/{eid}/ban")).get_json()["entry"]
    assert "review_note" not in banned
    r = env[OWNERS[0]].post(url(tail="/report"), json={"user_id": str(SPAMMER), "note": "more scam links"})
    assert r.status_code == 201 and r.get_json() == {"ok": True}
