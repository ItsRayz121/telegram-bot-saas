"""Rewards shop (rewards.py): rewards, buying with XP, roles, approval, refunds, the shop message."""
import os
import sys
import tempfile
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "rw.db"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402
import requests  # noqa: E402

import discord_api  # noqa: E402
import rewards  # noqa: E402

OWNER, STRANGER = 6651, 6652
G = 6661
SAFE, STAFF = 6671, 6672


@pytest.fixture(scope="module")
def app():
    import app as appmod
    from database import SessionLocal, init_db
    from models import Guild, User, UserGuild
    init_db()
    db = SessionLocal()
    db.add_all([User(id=u, username=f"u{u}") for u in (OWNER, STRANGER)])
    db.flush()
    db.add(Guild(id=G, name="Shop server", owner_id=OWNER, bot_present=True))
    db.flush()
    db.add(UserGuild(user_id=OWNER, guild_id=G, is_owner=True, can_manage=True))
    db.commit()
    db.close()
    SessionLocal.remove()
    return appmod.create_app()


@pytest.fixture(autouse=True)
def env(app, monkeypatch):
    import auth
    import social_alerts
    from config import Config
    from database import SessionLocal
    from models import (Giveaway, GiveawayEntry, Member, Reward, RewardRedemption, RewardShop, RewardWallet,
                        TempRole, UserNotification)
    db = SessionLocal()
    for m in (Giveaway, GiveawayEntry, Member, Reward, RewardRedemption, RewardShop, RewardWallet, TempRole,
              UserNotification):
        db.query(m).delete()
    db.add(Member(guild_id=G, user_id=7, xp=1000, level=11, wallet="0xabc"))
    db.add(Member(guild_id=G, user_id=8, xp=50, level=1))
    db.commit()
    db.close()
    SessionLocal.remove()
    monkeypatch.delenv("REWARDS_ENABLED", raising=False)
    e = NS(sent=[], edits=[], deleted=[], roles=[], status=None)

    def post(cid, tok, text, components=None, **kw):
        if e.status:
            raise requests.HTTPError(response=NS(status_code=e.status))
        e.sent.append(NS(channel=cid, text=text, components=components, **kw))
        return {"id": str(500 + len(e.sent))}

    def set_role(gid, uid, rid, add, token=None, reason=None):
        if e.status:
            raise requests.HTTPError(response=NS(status_code=e.status))
        e.roles.append((uid, rid, add))
    monkeypatch.setattr(rewards, "bot_token_for", lambda db, guild: "tok")
    monkeypatch.setattr(social_alerts, "bot_token_for", lambda db, guild: "tok")
    monkeypatch.setattr(discord_api, "post_message", post)
    monkeypatch.setattr(discord_api, "edit_message", lambda cid, mid, tok, body: e.edits.append(body))
    monkeypatch.setattr(discord_api, "delete_message", lambda cid, mid, tok: e.deleted.append(mid))
    monkeypatch.setattr(discord_api, "set_member_role", set_role)
    monkeypatch.setattr(discord_api, "get_guild_channels", lambda gid, token=None: [{"id": "5", "type": 0}])
    monkeypatch.setattr(discord_api, "get_guild_roles", lambda gid, token=None: [
        {"id": str(SAFE), "permissions": "0"}, {"id": str(STAFF), "permissions": str(1 << 3)}])
    import role_policy
    monkeypatch.setattr(role_policy, "check_roles", lambda db, gid, ids: {})

    def client(uid):
        c = app.test_client()
        c.set_cookie(Config.SESSION_COOKIE_NAME, auth._issue_session(uid))
        return c
    e.owner, e.stranger = client(OWNER), client(STRANGER)
    return e


URL = f"/api/guilds/{G}/rewards"


def _add(e, **over):
    r = e.owner.post(URL, json={"name": "Shoutout", "cost": 300, **over})
    assert r.status_code == 201, r.get_json()
    return r.get_json()["reward"]


def test_rewards_are_checked(env):
    assert env.owner.post(URL, json={"name": "", "cost": 1}).status_code == 400
    assert env.owner.post(URL, json={"name": "X", "cost": 1, "kind": "role", "role_id": str(STAFF)}).status_code == 400
    assert env.owner.post(URL, json={"name": "X", "cost": 1, "kind": "giveaway"}).status_code == 400
    assert env.stranger.get(URL).status_code in (403, 404)


def test_buying_spends_points_not_xp(env):
    from database import SessionLocal
    from models import Member
    r = _add(env)
    text, can = rewards.preview(G, r["id"], 7)
    assert can and "You have 1,000" in text
    assert rewards.buy(G, r["id"], 7, "ann").startswith("Done! You bought **Shoutout**. You have 700")
    assert rewards.buy(G, r["id"], 8, "bob") == "Shoutout costs 300 points. You have 50."
    assert rewards.preview(G, 0, 7)[0].startswith("You have 700 points")
    db = SessionLocal()
    assert db.get(Member, (G, 7)).xp == 1000
    db.close()
    SessionLocal.remove()


def test_role_reward_is_given_for_some_days(env):
    from database import SessionLocal
    from models import TempRole
    r = _add(env, kind="role", role_id=str(SAFE), role_days=7, cost=100)
    assert rewards.buy(G, r["id"], 7, "ann").startswith("Done!")
    assert env.roles == [(7, SAFE, True)]
    db = SessionLocal()
    t = db.query(TempRole).one()
    assert t.role_id == SAFE and t.ends_at > datetime.utcnow() + timedelta(days=6)
    db.close()
    SessionLocal.remove()
    assert rewards.buy(G, r["id"], 7, "ann", role_ids=[SAFE]) == "You already have that role."


def test_role_that_cannot_be_given_costs_nothing(env):
    r = _add(env, kind="role", role_id=str(SAFE), cost=100)
    env.status = 403
    assert rewards.buy(G, r["id"], 7, "ann") == "The bot couldn't give the role."
    assert rewards.preview(G, 0, 7)[0].startswith("You have 1,000")


def test_approval_holds_and_decline_refunds(env):
    r = _add(env, cost=200, stock=2, needs_approval=True)
    assert "waiting for an admin" in rewards.buy(G, r["id"], 7, "ann")
    ov = env.owner.get(URL).get_json()
    assert ov["pending"] == 1 and ov["rewards"][0]["stock"] == 1
    x = ov["redemptions"][0]["id"]
    assert env.owner.post(f"{URL}/redemptions/{x}", json={"decision": "decline"}).status_code == 200
    assert env.owner.post(f"{URL}/redemptions/{x}", json={"decision": "approve"}).status_code == 409
    assert rewards.preview(G, 0, 7)[0].startswith("You have 1,000")
    assert env.owner.get(URL).get_json()["rewards"][0]["stock"] == 2


def test_stock_whitelist_and_csv(env):
    r = _add(env, kind="whitelist", cost=10, stock=1)
    assert rewards.buy(G, r["id"], 8, "bob") == "Save your wallet first with /wallet."
    assert rewards.buy(G, r["id"], 7, "=ann").startswith("Done!")
    assert rewards.buy(G, r["id"], 7, "ann") == "Shoutout is sold out."
    csv = env.owner.get(f"{URL}/redemptions.csv").get_data(as_text=True)
    assert "0xabc" in csv and "'=ann" in csv


def test_giveaway_entry(env):
    from database import SessionLocal
    from models import Giveaway, GiveawayEntry
    db = SessionLocal()
    g = Giveaway(guild_id=G, prize="Nitro", channel_id=5, winner_count=1, status="active",
                 ends_at=datetime.utcnow() + timedelta(days=1))
    db.add(g)
    db.commit()
    gid = g.id
    db.close()
    SessionLocal.remove()
    r = _add(env, kind="giveaway", giveaway_id=gid, cost=50)
    assert rewards.buy(G, r["id"], 7, "ann").startswith("Done!")
    assert rewards.buy(G, r["id"], 7, "ann") == "You're already in that giveaway."
    db = SessionLocal()
    assert db.query(GiveawayEntry).filter_by(giveaway_id=gid, user_id=7).count() == 1
    db.close()
    SessionLocal.remove()


def test_shop_message_posted_replaced_refreshed(env):
    assert env.owner.post(f"{URL}/shop", json={"channel_id": "5"}).status_code == 409
    r = _add(env, stock=3)
    assert env.owner.post(f"{URL}/shop", json={"channel_id": "5"}).status_code == 201
    first = env.sent[-1]
    ids = [b["custom_id"] for row in first.components for b in row["components"]]
    assert ids == [f"gz:rw:{r['id']}", "gz:rw:me"] and "Shoutout" in first.embeds[0]["description"]
    env.owner.post(f"{URL}/shop", json={"channel_id": "5"})
    assert env.deleted == [501]
    rewards.buy(G, r["id"], 7, "ann")
    assert "2 left" in env.edits[-1]["embeds"][0]["description"]


def test_kill_switch(env, monkeypatch):
    r = _add(env)
    monkeypatch.setenv("REWARDS_ENABLED", "0")
    assert rewards.buy(G, r["id"], 7, "ann").startswith("The shop is closed")


def test_retention_keeps_pending_and_per_member_limited_redemptions(env):
    import retention
    from database import SessionLocal
    from models import Reward, RewardRedemption
    db = SessionLocal()
    free = Reward(guild_id=G, name="Free", cost=1)
    once = Reward(guild_id=G, name="Once", cost=1, per_member=1)
    db.add_all([free, once])
    db.flush()
    old = datetime.utcnow() - timedelta(days=retention.AUDIT_DAYS + 5)
    for rid, status in ((free.id, "done"), (free.id, "pending"), (once.id, "done")):
        db.add(RewardRedemption(reward_id=rid, guild_id=G, user_id=7, reward_name="x", cost=1, status=status,
                                created_at=old))
    db.commit()
    where = next(t[3] for t in retention._TABLES if t[0] == "reward_redemptions")
    assert retention._prune_table(db, "reward_redemptions", "created_at", retention.AUDIT_DAYS,
                                  dry_run=False, extra_where=where) == 1
    left = {(r.reward_id, r.status) for r in db.query(RewardRedemption).all()}
    assert left == {(free.id, "pending"), (once.id, "done")}
    db.close()
    SessionLocal.remove()


def test_a_double_press_is_caught_after_the_wallet_lock(env):
    from database import SessionLocal
    from models import Reward, RewardRedemption
    db = SessionLocal()
    once = Reward(guild_id=G, name="Once", cost=1, per_member=1)
    role = Reward(guild_id=G, name="VIP", cost=1, kind="role", role_id=SAFE)
    db.add_all([once, role])
    db.flush()
    assert rewards._raced(db, once, 7) is None and rewards._raced(db, role, 7) is None
    for r in (once, role):                                                     # the first press, committed
        db.add(RewardRedemption(reward_id=r.id, guild_id=G, user_id=7, reward_name=r.name, cost=1))
    db.commit()
    assert "at most" in rewards._raced(db, once, 7)
    assert rewards._raced(db, role, 7) == "You already have that role."
    db.close()
    SessionLocal.remove()
