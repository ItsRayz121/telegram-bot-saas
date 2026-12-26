"""Share a whole bot on Discord: what a share covers, codes, roles, revoke, kill switch.

Run from discord-board/backend:  python -m pytest tests/test_bot_sharing.py
"""
import os
import sys
import tempfile

os.environ.setdefault("DATABASE_URL", f"sqlite:///{os.path.join(tempfile.mkdtemp(), 'share.db')}")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

OWNER, FRIEND, STRANGER = 8871, 8872, 8873
A, B, C, D = 8881, 8882, 8883, 8884     # A+B official, C custom bot, D someone else's


@pytest.fixture()
def w():
    import app as appmod
    import auth
    from config import Config
    from database import SessionLocal, init_db
    from models import (BotShare, BotShareInvite, CustomBot, Guild, GuildTeamMember, User, UserGuild)
    init_db()
    db = SessionLocal()

    def clean():
        for m, c in ((BotShare, BotShare.owner_id), (BotShareInvite, BotShareInvite.owner_id), (UserGuild, UserGuild.user_id),
                     (GuildTeamMember, GuildTeamMember.user_id), (CustomBot, CustomBot.owner_user_id)):
            if m is CustomBot:
                db.query(Guild).filter(Guild.id.in_((A, B, C, D))).delete(synchronize_session=False)
            db.query(m).filter(c.in_((OWNER, FRIEND, STRANGER))).delete(synchronize_session=False)
        db.query(User).filter(User.id.in_((OWNER, FRIEND, STRANGER))).delete(synchronize_session=False)
        db.commit()
    clean()
    db.add_all([User(id=OWNER, username="olga"), User(id=FRIEND, username="finn"), User(id=STRANGER, username="stan")])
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
    assert opens(w.fr) == set() and w.own.get("/api/bot-team/bots").status_code == 503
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
