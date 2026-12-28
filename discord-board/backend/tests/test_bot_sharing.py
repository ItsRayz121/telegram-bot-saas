"""Share a whole bot on Discord: what a share covers, codes, roles, revoke, kill switch.

Run from discord-board/backend:  python -m pytest tests/test_bot_sharing.py
"""
import os
import sys
import tempfile
import threading

os.environ.setdefault("DATABASE_URL", f"sqlite:///{os.path.join(tempfile.mkdtemp(), 'share.db')}")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from datetime import datetime, timedelta  # noqa: E402

import pytest  # noqa: E402

OWNER, FRIEND, STRANGER = 8871, 8872, 8873
A, B, C, D = 8881, 8882, 8883, 8884     # A+B official, C custom bot, D someone else's


@pytest.fixture()
def w():
    import app as appmod
    import auth
    from config import Config
    from database import SessionLocal, init_db
    from models import (BotShare, BotShareBlock, BotShareInvite, CustomBot, Guild, GuildTeamMember, User, UserGuild)
    init_db()
    db = SessionLocal()

    def clean():
        for m, c in ((BotShare, BotShare.owner_id), (BotShareBlock, BotShareBlock.user_id), (BotShareInvite, BotShareInvite.owner_id), (UserGuild, UserGuild.user_id),
                     (GuildTeamMember, GuildTeamMember.user_id), (CustomBot, CustomBot.owner_user_id)):
            if m is CustomBot:
                db.query(Guild).filter(Guild.id.in_((A, B, C, D))).delete(synchronize_session=False)
            db.query(m).filter(c.in_((OWNER, FRIEND, STRANGER))).delete(synchronize_session=False)
        db.query(User).filter(User.id.in_((OWNER, FRIEND, STRANGER))).delete(synchronize_session=False)
        db.commit()
    clean()
    db.add_all([User(id=OWNER, username="olga", guilds_synced_at=datetime.utcnow()), User(id=FRIEND, username="finn"), User(id=STRANGER, username="stan")])
    db.flush()
    bot = CustomBot(owner_user_id=OWNER, application_id=1, bot_user_id=88710, bot_username="GateBot", token_encrypted="x")
    db.add(bot)
    db.flush()
    db.add_all([Guild(id=A, name="A", owner_id=OWNER, bot_present=True), Guild(id=B, name="B", owner_id=OWNER, bot_present=True),
                Guild(id=C, name="C", owner_id=OWNER, custom_bot_id=bot.id), Guild(id=D, name="D", owner_id=STRANGER, bot_present=True)])
    db.flush()
    db.add_all([UserGuild(user_id=OWNER, guild_id=i, can_manage=True, is_owner=True) for i in (A, B, C)])
    db.add(UserGuild(user_id=OWNER, guild_id=D, can_manage=False))
    db.commit()

    def client(uid):
        c = appmod.app.test_client()
        c.set_cookie(Config.SESSION_COOKIE_NAME, auth._issue_session(uid))
        return c
    yield type("W", (), dict(db=db, bot=bot.id, own=client(OWNER), fr=client(FRIEND), st=client(STRANGER)))
    db.rollback()
    clean()
    db.close()
    SessionLocal.remove()


def share(w, key, role="manager", who=None):
    code = w.own.post(f"/api/bot-team/bots/{key}/team/invites", json={"role": role}).get_json()["invite"]["code"]
    return code, (who or w.fr).post("/api/team/redeem", json={"code": code})


def opens(c):
    return {i for i in (A, B, C, D) if c.get(f"/api/guilds/{i}").status_code == 200}


def test_official_share_covers_only_the_servers_the_owner_manages(w):
    assert opens(w.fr) == set()
    code, r = share(w, "official")
    assert r.status_code == 200 and r.get_json()["server_count"] == 2 and r.get_json()["scope"] == "bot"
    assert opens(w.fr) == {A, B}
    listed = w.fr.get("/api/guilds").get_json()["guilds"]
    assert {g["id"] for g in listed} == {str(A), str(B)} and all(g["via_team"] for g in listed)
    assert w.st.post("/api/team/redeem", json={"code": code}).status_code == 404           # one use only
    # The owner loses Manage Server on B: the share stops covering it at once.
    from models import UserGuild
    w.db.get(UserGuild, {"user_id": OWNER, "guild_id": B}).can_manage = False
    w.db.commit()
    assert opens(w.fr) == {A}


def test_custom_bot_share_roles_and_servers_added_later(w):
    from models import Guild, UserGuild
    key = f"bot:{w.bot}"
    assert share(w, key, "viewer")[1].status_code == 200
    assert opens(w.fr) == {C}
    assert w.fr.get(f"/api/guilds/{C}").get_json()["your_role"] == "viewer"
    assert w.fr.put(f"/api/guilds/{C}/settings", json={}).status_code == 403
    w.db.get(Guild, A).custom_bot_id = w.bot                                               # moved to the bot later
    w.db.commit()
    assert opens(w.fr) == {A, C}
    assert w.own.put(f"/api/bot-team/bots/{key}/team/members/{FRIEND}", json={"role": "manager"}).status_code == 200
    assert w.fr.get(f"/api/guilds/{C}").get_json()["your_role"] == "manager"
    # A manager through a share can't hand out access.
    assert w.fr.post(f"/api/guilds/{C}/team/invites", json={}).status_code == 403
    assert w.fr.post(f"/api/bot-team/bots/{key}/team/invites", json={}).status_code == 404
    w.db.add(UserGuild(user_id=FRIEND, guild_id=D, can_manage=False))
    w.db.commit()
    assert D not in opens(w.fr)


def test_a_seat_on_one_server_wins(w):
    from models import GuildTeamMember
    share(w, "official")
    w.db.add(GuildTeamMember(guild_id=A, user_id=FRIEND, role="viewer"))
    w.db.commit()
    roles = {i: w.fr.get(f"/api/guilds/{i}").get_json()["your_role"] for i in (A, B)}
    assert roles == {A: "viewer", B: "manager"}


def test_lists_revoke_leave_and_limit(w):
    key = f"bot:{w.bot}"
    share(w, "official")
    bots = w.own.get("/api/bot-team/bots").get_json()["bots"]
    assert [(b["key"], b["group_count"], b["people"]) for b in bots] == [("official", 2, 1), (key, 1, 0)]
    team = w.own.get("/api/bot-team/bots/official/team").get_json()
    assert team["members"][0]["user_id"] == str(FRIEND) and team["members"][0]["full_name"] == "finn"
    mine = w.fr.get("/api/bot-team/mine").get_json()["bots"]
    assert mine[0]["label"] == "Guildizer" and mine[0]["owner_name"] == "olga"
    assert w.st.delete(f"/api/bot-team/shares/{mine[0]['bot_key']}").status_code == 404     # not theirs
    assert w.fr.delete(f"/api/bot-team/shares/{mine[0]['bot_key']}").status_code == 200
    assert opens(w.fr) == set()
    share(w, key)
    assert w.own.delete(f"/api/bot-team/bots/{key}/team/members/{FRIEND}").status_code == 200
    assert opens(w.fr) == set()
    made = [w.own.post(f"/api/bot-team/bots/{key}/team/invites", json={}).status_code for _ in range(11)]
    assert made.count(201) == 10 and made[-1] == 403
    code = w.own.get(f"/api/bot-team/bots/{key}/team").get_json()["invites"][0]
    assert w.own.delete(f"/api/bot-team/bots/{key}/team/invites/{code['id']}").status_code == 200
    assert w.fr.post("/api/team/redeem", json={"code": code["code"]}).status_code == 404


def test_own_code_expired_code_and_kill_switch(w, monkeypatch):
    from datetime import datetime
    from models import BotShareInvite
    assert share(w, "official", who=w.own)[1].status_code == 400
    code = w.own.post("/api/bot-team/bots/official/team/invites", json={}).get_json()["invite"]["code"]
    w.db.query(BotShareInvite).filter_by(code=code).update({"expires_at": datetime(2026, 1, 1)})
    w.db.commit()
    assert w.fr.post("/api/team/redeem", json={"code": code}).status_code == 404
    share(w, "official")
    assert opens(w.fr) == {A, B}
    monkeypatch.setenv("GUILD_BOT_SHARING", "0")
    paused = w.own.get("/api/bot-team/bots").get_json()
    assert opens(w.fr) == set() and paused["paused"] and paused["bots"][0]["people"] == 1
    assert w.own.get("/api/bot-team/bots/official/team").get_json()["members"]              # who to remove is still visible
    assert w.own.post("/api/bot-team/bots/official/team/invites", json={}).status_code == 503
    assert w.own.delete(f"/api/bot-team/bots/official/team/members/{FRIEND}").status_code == 200


def test_bad_keys_and_deleted_bot(w):
    from models import BotShare
    for key in ("bot:999999", "bot:x", "nope", "bot:99999999999999"):
        assert w.own.get(f"/api/bot-team/bots/{key}/team").status_code == 404
    share(w, f"bot:{w.bot}")
    assert w.own.delete(f"/api/custom-bots/{w.bot}").status_code == 200
    assert w.db.query(BotShare).filter_by(user_id=FRIEND).count() == 0


def test_a_shared_manager_cannot_move_a_server_to_their_own_bot(w):
    from models import CustomBot, Guild
    mine = CustomBot(owner_user_id=FRIEND, application_id=2, bot_user_id=88720, bot_username="Mine", token_encrypted="x")
    w.db.add(mine)
    w.db.commit()
    mine_id = mine.id
    share(w, "official")
    assert w.fr.post(f"/api/custom-bots/{mine_id}/guilds/{A}").status_code == 403
    w.db.expire_all()
    assert w.db.get(Guild, A).custom_bot_id is None
    assert w.own.post(f"/api/custom-bots/{w.bot}/guilds/{A}").status_code == 200


def test_removing_a_seat_or_blocking_beats_the_share(w):
    from models import GuildTeamMember
    team = f"/api/guilds/{A}/team"
    share(w, "official")
    w.db.add(GuildTeamMember(guild_id=A, user_id=FRIEND, role="viewer"))
    w.db.commit()
    assert w.own.delete(f"{team}/members/{FRIEND}").status_code == 200
    assert opens(w.fr) == {B}                                   # not raised to the share's manager role
    assert {g["id"] for g in w.fr.get("/api/guilds").get_json()["guilds"]} == {str(B)}
    seen = w.own.get(team).get_json()["inherited"]
    assert [(p["user_id"], p["blocked"], p["shared_by"]) for p in seen] == [(str(FRIEND), True, "olga")]
    assert w.own.delete(f"{team}/members/{FRIEND}").status_code == 404
    assert w.fr.post(f"/api/guilds/{B}/team/members/{FRIEND}/allow").status_code == 403
    assert w.own.post(f"{team}/members/{FRIEND}/allow").status_code == 200
    assert opens(w.fr) == {A, B}
    assert w.own.delete(f"{team}/members/{FRIEND}").status_code == 200       # block without a seat
    assert opens(w.fr) == {B}
    assert w.own.delete(f"{team}/members/{STRANGER}").status_code == 404


def test_a_shared_manager_sees_no_codes_and_no_payments(w):
    share(w, "official")
    assert w.own.post(f"/api/guilds/{A}/team/invites", json={}).status_code == 201
    mine, theirs = (c.get(f"/api/guilds/{A}/team").get_json() for c in (w.own, w.fr))
    assert mine["invites"] and mine["can_edit"] and theirs["invites"] == [] and theirs["can_edit"] is False
    assert w.own.get(f"/api/guilds/{A}/billing/history").status_code == 200
    assert w.fr.get(f"/api/guilds/{A}/billing/history").status_code == 403


def test_share_pauses_when_the_owners_servers_cannot_be_confirmed(w):
    from models import User
    share(w, "official")
    for at, want in ((None, set()), (datetime.utcnow() - timedelta(days=8), set()), (datetime.utcnow(), {A, B})):
        w.db.query(User).filter_by(id=OWNER).update({"guilds_synced_at": at})
        w.db.commit()
        assert opens(w.fr) == want


def test_loading_servers_rechecks_the_owner_with_discord(w, monkeypatch):
    import account_link
    import bot_sharing
    import discord_api
    from models import User
    share(w, "official")
    owner = w.db.get(User, OWNER)
    account_link.store_refresh_token(owner, "r1")
    old = datetime.utcnow() - timedelta(hours=13)
    owner.guilds_synced_at = old
    w.db.commit()
    calls = []

    def load():
        got = w.fr.get("/api/guilds").get_json()["guilds"]
        bot_sharing._recheck.join(20)          # the re-check runs in the background
        w.db.expire_all()
        return got

    def down(tok):
        calls.append(tok)
        raise RuntimeError("discord down")
    monkeypatch.setattr(discord_api, "refresh_token", down)
    assert len(load()) == 2
    assert len(load()) == 2                    # no second try within minutes
    assert calls == ["r1"] and w.db.get(User, OWNER).guilds_synced_at == old        # a failure confirms nothing
    w.db.query(User).filter_by(id=OWNER).update({"guilds_tried_at": old})
    w.db.commit()
    monkeypatch.setattr(discord_api, "refresh_token", lambda t: {"access_token": "a", "refresh_token": "r2"})
    monkeypatch.setattr(discord_api, "get_user_guilds", lambda t: [{"id": str(A), "name": "A", "owner": True, "permissions": "0"},
                                                                    {"id": str(B), "name": "B", "permissions": "0"}])
    load()
    assert {g["id"] for g in load()} == {str(A)}                # demoted on B
    assert opens(w.fr) == {A}


def test_an_old_list_gives_no_access_while_it_is_being_checked(w, monkeypatch):
    import bot_sharing
    import account_link
    import discord_api
    from models import User
    share(w, "official")
    owner = w.db.get(User, OWNER)
    account_link.store_refresh_token(owner, "r1")
    owner.guilds_synced_at = datetime.utcnow() - timedelta(days=8)
    w.db.commit()
    entered, release = threading.Event(), threading.Event()

    def slow(tok):
        entered.set()
        release.wait(20)
        raise RuntimeError("discord down")
    monkeypatch.setattr(discord_api, "refresh_token", slow)
    try:
        w.fr.get("/api/guilds")                # does not wait for Discord
        assert entered.wait(20)
        assert opens(w.fr) == set()
    finally:
        release.set()
        bot_sharing._recheck.join(20)
    assert opens(w.fr) == set()


def test_a_server_under_someone_elses_bot_is_marked(w):
    from models import UserGuild
    w.db.add(UserGuild(user_id=FRIEND, guild_id=C, can_manage=True))
    w.db.commit()
    mark = lambda c: {g["id"]: g["others_bot"] for g in c.get("/api/guilds").get_json()["guilds"]}
    assert mark(w.fr) == {str(C): True}
    assert mark(w.own) == {str(A): False, str(B): False, str(C): False}


def test_disconnecting_pauses_shares_and_deleting_the_account_ends_them(w):
    from models import BotShare, User
    share(w, "official")
    assert w.own.post("/auth/telegizer/unlink", json={}).status_code == 200
    assert opens(w.fr) == set() and w.db.query(BotShare).filter_by(owner_id=OWNER).count() == 1
    import app as appmod
    import auth
    from config import Config
    w.db.expire_all()
    w.db.query(User).filter_by(id=OWNER).update({"guilds_synced_at": datetime.utcnow()})
    w.db.commit()
    c = appmod.app.test_client()
    c.set_cookie(Config.SESSION_COOKIE_NAME, auth._issue_session(OWNER, epoch=1))     # signed in again
    assert opens(w.fr) == {A, B}
    assert c.post("/auth/telegizer/unlink", json={"all": True}).status_code == 200
    w.db.expire_all()
    assert opens(w.fr) == set() and w.db.query(BotShare).filter_by(owner_id=OWNER).count() == 0
