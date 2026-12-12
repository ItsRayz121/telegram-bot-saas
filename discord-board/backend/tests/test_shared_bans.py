"""Shared ban list across one owner's servers (official bot and custom bots)."""
import asyncio
import os
import sys
import tempfile
import threading
from types import SimpleNamespace as NS

os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "sb.db"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import discord  # noqa: E402
import pytest  # noqa: E402

import shared_bans as sb  # noqa: E402

OWNER, OTHER, MANAGER = 7001, 7002, 7003
A, B, OFF, FOREIGN, CUSTOM = 7101, 7102, 7103, 7104, 7105
STAFF_ROLE = 7201


@pytest.fixture(scope="module")
def app():
    import app as appmod
    from database import SessionLocal, init_db
    from models import CustomBot, Guild, GuildTeamMember, ModerationSettings, Role, User, UserGuild
    init_db()
    db = SessionLocal()
    db.add_all([User(id=u, username=f"u{u}") for u in (OWNER, OTHER, MANAGER)])
    db.flush()
    db.add(CustomBot(id=71, owner_user_id=OWNER, application_id=1, bot_user_id=71, token_encrypted="x"))
    for gid, owner, on in ((A, OWNER, True), (B, OWNER, True), (OFF, OWNER, False), (FOREIGN, OTHER, True),
                           (CUSTOM, OWNER, True)):
        db.add(Guild(id=gid, name=f"S{gid}", owner_id=owner, bot_present=gid != CUSTOM,
                     custom_bot_id=71 if gid == CUSTOM else None))
        db.flush()
        db.add(ModerationSettings(guild_id=gid, extra={"shared_bans": {"enabled": on}}))
    db.add(UserGuild(user_id=OWNER, guild_id=A, is_owner=True, can_manage=True))
    db.add(UserGuild(user_id=OTHER, guild_id=FOREIGN, is_owner=True, can_manage=True))
    db.add(GuildTeamMember(guild_id=A, user_id=MANAGER, role="manager"))
    db.add(Role(id=STAFF_ROLE, guild_id=B, name="Mod", permissions=1 << 1, position=1))
    db.commit()
    db.close()
    SessionLocal.remove()
    return appmod.create_app()


@pytest.fixture(autouse=True)
def rest(app, monkeypatch):
    from database import SessionLocal
    from models import ProtectionEvent, ScheduledModAction, SharedBan
    db = SessionLocal()
    for m in (SharedBan, ScheduledModAction, ProtectionEvent):
        db.query(m).delete()
    db.commit()
    db.close()
    SessionLocal.remove()
    sb._paused.clear()
    calls, roles = [], {}
    monkeypatch.delenv("SHARED_BANS_ENABLED", raising=False)
    monkeypatch.setattr(sb, "SETTLE_SECONDS", 0)
    monkeypatch.setattr(sb, "PAUSE_SECONDS", 0)
    monkeypatch.setattr(sb.team_direct, "bot_token_for", lambda db, gd: f"tok{gd.custom_bot_id or ''}")
    monkeypatch.setattr(sb.discord_api, "get_member",
                        lambda gid, uid, token=None: {"roles": roles[(gid, uid)]} if (gid, uid) in roles else None)
    monkeypatch.setattr(sb.discord_api, "ban_member",
                        lambda gid, uid, reason=None, token=None: calls.append(("ban", gid, uid, token)))
    monkeypatch.setattr(sb.discord_api, "unban_member",
                        lambda gid, uid, reason=None, token=None: calls.append(("unban", gid, uid, token)))
    return NS(calls=calls, roles=roles)


def _guild(gid, reason="Scam", undone=False):
    async def fetch_ban(user):
        if undone:
            raise discord.NotFound(NS(status=404, reason="x"), "gone")
        return NS(reason=reason)
    return NS(id=gid, fetch_ban=fetch_ban)


class U:
    def __init__(self, uid, bot=False):
        self.id, self.bot = uid, bot

    def __str__(self):
        return f"user{self.id}"


def ban(gid, uid, **kw):
    asyncio.run(sb.on_ban(_guild(gid, **kw), U(uid)))


def _rows():
    from models import SharedBan
    return sb._db(lambda db: [(r.user_id, r.lifted_at is None, sorted(r.applied_guilds or []))
                              for r in db.query(SharedBan).all()])


def test_ban_reaches_opted_in_servers_with_each_servers_own_bot(rest):
    ban(A, 1)
    assert sorted(rest.calls) == [("ban", B, 1, "tok"), ("ban", CUSTOM, 1, "tok71")]
    assert _rows() == [(1, True, [str(B), str(CUSTOM)])]
    ban(B, 1)                                   # the event our own ban causes there
    assert len(rest.calls) == 2


def test_ban_in_a_custom_bot_server_is_shared(rest):
    ban(CUSTOM, 2)
    assert {c[1] for c in rest.calls} == {A, B}


def test_not_shared(rest, monkeypatch):
    import moderation_runtime
    ban(OFF, 3)
    ban(A, 4, undone=True)
    sb._db(lambda db: moderation_runtime.schedule_unban(db, A, 5, "x", 3600, "tempban"))
    ban(A, 5)
    asyncio.run(sb.on_ban(_guild(A), U(6, bot=True)))
    monkeypatch.setenv("SHARED_BANS_ENABLED", "0")
    ban(A, 7)
    assert rest.calls == [] and _rows() == []


def test_staff_of_another_server_is_never_banned_there(rest):
    from models import ProtectionEvent
    rest.roles[(B, 8)] = [str(STAFF_ROLE)]
    ban(A, 8)
    assert {c[1] for c in rest.calls} == {CUSTOM}
    assert sb._db(lambda db: [e.action for e in db.query(ProtectionEvent).filter_by(guild_id=B)]) == ["skipped_staff"]


def _timers():
    from models import ScheduledModAction
    return sb._db(lambda db: {(r.guild_id, r.user_id) for r in db.query(ScheduledModAction).filter_by(done=False)})


def test_an_old_temporary_ban_cannot_end_a_shared_ban(rest):
    """Banned for a week in B, then for good in A: B's timer used to lift it in every server."""
    import moderation_runtime as mr
    sb._db(lambda db: mr.schedule_unban(db, B, 11, "x", 3600, "tempban"))
    sb._db(lambda db: mr.schedule_unban(db, B, 12, "someone else", 3600, "tempban"))
    ban(A, 11)
    assert _timers() == {(B, 12)}


def test_unban_and_a_new_temporary_ban_drop_the_old_timer(app, rest, monkeypatch):
    import bot_core
    import moderation_runtime as mr
    monkeypatch.setattr(bot_core, "serves", lambda client, gid: True)
    sb._db(lambda db: mr.schedule_unban(db, OFF, 13, "x", 3600, "first"))
    sb._db(lambda db: mr.schedule_unban(db, OFF, 13, "x", 7200, "second"))
    from models import ScheduledModAction
    assert sb._db(lambda db: [r.reason for r in db.query(ScheduledModAction).filter_by(done=False)]) == ["second"]
    asyncio.run(bot_core.CoreMixin.on_member_unban(NS(), NS(id=OFF), U(13)))
    assert _timers() == set()


def test_unban_lifts_everywhere(rest):
    ban(A, 9)
    rest.calls.clear()
    asyncio.run(sb.on_unban(NS(id=B), U(9)))
    assert {c[:2] for c in rest.calls} == {("unban", A), ("unban", B), ("unban", CUSTOM)}
    assert _rows()[0][1] is False
    rest.calls.clear()
    asyncio.run(sb.on_unban(NS(id=A), U(9)))    # the event our own unban causes
    assert rest.calls == []


def test_mass_ban_by_a_rogue_admin_stops_being_shared(rest, monkeypatch):
    from models import ProtectionEvent
    monkeypatch.setattr(sb, "BURST_LIMIT", 3)
    for uid in range(20, 27):
        ban(A, uid)
    assert len(_rows()) == 3
    assert sb._db(lambda db: db.query(ProtectionEvent).filter_by(guild_id=A, action="paused").count()) == 1


def test_listed_person_is_banned_on_join(rest):
    banned = []

    def member(gid, uid):
        async def do(reason=None, delete_message_days=0):
            banned.append((gid, uid))
        return NS(id=uid, guild=NS(id=gid), ban=do)
    ban(A, 30)
    assert asyncio.run(sb.enforce_join(member(B, 30))) is True
    assert asyncio.run(sb.enforce_join(member(B, 31))) is False
    assert asyncio.run(sb.enforce_join(member(OFF, 30))) is False
    assert asyncio.run(sb.enforce_join(member(FOREIGN, 30))) is False
    assert banned == [(B, 30)]


def _client(app, uid):
    import auth
    from config import Config
    c = app.test_client()
    c.set_cookie(Config.SESSION_COOKIE_NAME, auth._issue_session(uid, auth._user_epoch(uid) or 0, fresh_login=True))
    return c


def test_dashboard(app, rest, monkeypatch):
    def joined(fn, rid):     # a real thread (sessions are per thread), but finished before we look
        t = threading.Thread(target=fn, args=(rid,))
        t.start()
        t.join()
    monkeypatch.setattr(sb, "in_background", joined)
    c, url = _client(app, OWNER), f"/api/guilds/{A}/shared-bans"
    assert c.post(url, json={"user_id": "bob"}).status_code == 400
    assert c.post(url, json={"user_id": str(OWNER)}).status_code == 400
    uid = "123456789012345678"
    assert c.post(url, json={"user_id": uid}).status_code == 201
    body = c.get(url).get_json()
    assert body["total"] == 1 and body["group_count"] == 3
    assert body["bans"][0]["user_id"] == uid and body["bans"][0]["applied_count"] == 3
    assert c.get(url + "?q=" + uid).get_json()["bans"] and not c.get(url + "?q=nobody").get_json()["bans"]
    m = _client(app, MANAGER)
    hidden = m.get(url).get_json()
    assert hidden["is_owner"] is False and hidden["bans"] == [] and "groups" not in hidden
    assert m.post(url, json={"user_id": uid}).status_code == 403
    bid = body["bans"][0]["id"]
    assert m.delete(f"{url}/{bid}").status_code == 403
    assert _client(app, OTHER).delete(f"/api/guilds/{FOREIGN}/shared-bans/{bid}").status_code == 404
    assert c.delete(f"{url}/{bid}").status_code == 200
    assert c.get(url).get_json()["total"] == 0


def test_only_the_owner_can_switch_it(app):
    url = f"/api/guilds/{A}/moderation"
    m, c = _client(app, MANAGER), _client(app, OWNER)
    assert m.put(url, json={"shared_bans": {"enabled": False}}).status_code == 200
    assert c.get(url).get_json()["shared_bans"]["enabled"] is True
    c.put(url, json={"shared_bans": {"enabled": False}})
    assert c.get(url).get_json()["shared_bans"]["enabled"] is False
    c.put(url, json={"shared_bans": {"enabled": True}})
