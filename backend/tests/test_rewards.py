"""Rewards shop (rewards.py) on both bot types: rewards, buying with XP, approval, refunds, the shop message.

Run from the repo root:  python -m pytest backend/tests/test_rewards.py
"""
import base64
import os
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-" + "j" * 40)                       # throwaway, built at runtime
os.environ.setdefault("ENCRYPTION_KEY", base64.urlsafe_b64encode(b"t" * 32).decode())
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token
from sqlalchemy.pool import StaticPool

from backend import group_ref, rewards
from backend.models import (db, Bot, Giveaway, GiveawayEntry, Group, Member, OfficialMember, RewardRedemption,
                            RewardWallet, TelegramGroup, User, UserNotification)
import backend.assistant.hub_models  # noqa: F401
from backend.routes.rewards import rewards_bp

CHAT = "-5003"


@pytest.fixture(params=["official", "custom"])
def env(request, monkeypatch):
    monkeypatch.delenv("REWARDS_ENABLED", raising=False)
    monkeypatch.setattr("backend.middleware.rate_limit._get_redis", lambda: None)
    monkeypatch.setattr("backend.middleware.rate_limit._fallback_check", lambda *a: True)
    rewards._taps.clear()
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", JWT_SECRET_KEY=os.environ["JWT_SECRET_KEY"],
                      SQLALCHEMY_ENGINE_OPTIONS={"poolclass": StaticPool, "connect_args": {"check_same_thread": False}},
                      JWT_TOKEN_LOCATION=["headers"], TESTING=True, SECRET_KEY="x")
    db.init_app(app)
    JWTManager(app)
    app.register_blueprint(rewards_bp)
    e = NS(app=app, sent=[], edits=[], deleted=[], refuse=None, kind=request.param)

    def call(token, method, timeout=15, **p):
        if method == "editMessageText":
            e.edits.append(p)
            return True, True
        if method == "deleteMessage":
            e.deleted.append(p["message_id"])
            return True, True
        if e.refuse:
            return False, e.refuse
        e.sent.append(p)
        return True, {"message_id": 600 + len(e.sent)}
    monkeypatch.setattr(group_ref, "telegram_call", call)
    with app.app_context():
        db.create_all()
        owner, other = (User(email=f"{n}@x.io", full_name=n, auth_provider="email") for n in "ab")
        owner.subscription_tier = "pro"
        db.session.add_all([owner, other])
        db.session.flush()
        if request.param == "official":
            db.session.add(TelegramGroup(telegram_group_id=CHAT, title="Crypto", owner_user_id=owner.id,
                                         bot_status="active", settings={}))
            db.session.flush()
            db.session.add(OfficialMember(telegram_group_id=CHAT, telegram_user_id="7", xp=1000, level=11,
                                          wallet_address="0xabc"))
            db.session.add(OfficialMember(telegram_group_id=CHAT, telegram_user_id="8", xp=50, level=1))
            e.url, e.bot_key = f"/api/telegram-groups/{CHAT}/rewards", "official"
        else:
            bot = Bot(user_id=owner.id, bot_username="my_bot", bot_token="x", is_active=True)
            bot.set_token("1:abc")
            db.session.add(bot)
            db.session.flush()
            g = Group(bot_id=bot.id, telegram_group_id=CHAT, group_name="Crypto", settings={})
            db.session.add(g)
            db.session.flush()
            db.session.add(Member(group_id=g.id, telegram_user_id="7", xp=1000, level=11, wallet_address="0xabc"))
            db.session.add(Member(group_id=g.id, telegram_user_id="8", xp=50, level=1))
            e.url, e.bot_key = f"/api/bots/{bot.id}/groups/{g.id}/rewards", f"bot:{bot.id}"
        db.session.commit()
        auth = {"Authorization": f"Bearer {create_access_token(str(owner.id))}"}
        e.stranger = {"Authorization": f"Bearer {create_access_token(str(other.id))}"}
        e.client = client = app.test_client()
        e.api = lambda method, path="", **body: getattr(client, method)(e.url + path, headers=auth, json=body or None)
        e.ref = lambda: group_ref.get(CHAT, e.bot_key)
        yield e
        db.session.remove()


def add(e, **over):
    r = e.api("post", "", **{"name": "Shoutout", "cost": 300, **over})
    assert r.status_code == 201, r.get_json()
    return r.get_json()["reward"]


def xp_of(e, uid):
    m = (OfficialMember.query.filter_by(telegram_user_id=str(uid)).first() if e.kind == "official"
         else Member.query.filter_by(telegram_user_id=str(uid)).first())
    return m.xp


def test_rewards_are_checked(env):
    assert env.api("post", "", name="", cost=10).status_code == 400
    assert env.api("post", "", name="X", cost=0).status_code == 400
    assert env.api("post", "", name="X", cost=10, kind="title").status_code == 400
    assert env.api("post", "", name="X", cost=10, kind="giveaway").status_code == 400     # no running giveaway
    assert env.client.get(env.url, headers=env.stranger).status_code == 404


def test_two_taps_buy_and_spending_keeps_xp_and_level(env):
    r = add(env)
    ref = env.ref()
    first = rewards.buy(ref, r["id"], 7, "@ann")
    assert "Tap it again" in first
    assert rewards.buy(ref, r["id"], 7, "@ann").startswith("Done! You bought Shoutout. You have 700")
    assert rewards.balance(ref, 7) == (700, 1000, 300)
    assert xp_of(env, 7) == 1000                    # XP (and so level) untouched
    assert rewards.buy(ref, r["id"], 8, "Bob", confirm=True) == "Shoutout costs 300 points. You have 50."
    rows = env.api("get").get_json()["redemptions"]
    assert [(x["name"], x["status"], x["cost"]) for x in rows] == [("@ann", "done", 300)]


def test_never_overspends(env):
    r = add(env, cost=400)
    ref = env.ref()
    assert rewards.buy(ref, r["id"], 7, "Ann", confirm=True).startswith("Done!")
    assert rewards.buy(ref, r["id"], 7, "Ann", confirm=True).startswith("Done!")
    assert rewards.buy(ref, r["id"], 7, "Ann", confirm=True) == "Shoutout costs 400 points. You have 200."
    assert RewardWallet.query.one().spent == 800


def test_stock_and_per_member_limit(env):
    r = add(env, cost=10, stock=1)
    ref = env.ref()
    assert rewards.buy(ref, r["id"], 7, "Ann", confirm=True).startswith("Done!")
    assert rewards.buy(ref, r["id"], 8, "Bob", confirm=True) == "Shoutout is sold out."
    once = add(env, name="Once", cost=10, per_member=1)
    assert rewards.buy(ref, once["id"], 7, "Ann", confirm=True).startswith("Done!")
    assert "at most" in rewards.buy(ref, once["id"], 7, "Ann", confirm=True)


def test_approval_holds_points_and_decline_gives_them_back(env):
    r = add(env, cost=200, stock=3, needs_approval=True)
    ref = env.ref()
    assert "waiting for an admin" in rewards.buy(ref, r["id"], 7, "Ann", confirm=True)
    assert rewards.balance(ref, 7)[0] == 800
    assert UserNotification.query.count() == 1
    rewards.buy(ref, r["id"], 7, "Ann", confirm=True)
    assert UserNotification.query.count() == 1      # told once, not per request
    ov = env.api("get").get_json()
    assert ov["pending"] == 2 and ov["rewards"][0]["stock"] == 1
    a, b = [x["id"] for x in ov["redemptions"]]
    assert env.api("post", f"/redemptions/{a}", decision="decline").status_code == 200
    assert env.api("post", f"/redemptions/{a}", decision="approve").status_code == 409
    assert env.api("post", f"/redemptions/{b}", decision="approve").get_json()["warning"] is None
    assert rewards.balance(env.ref(), 7)[0] == 800
    assert env.api("get").get_json()["rewards"][0]["stock"] == 2


def test_whitelist_needs_a_saved_wallet(env):
    r = add(env, kind="whitelist", cost=10)
    ref = env.ref()
    assert "Save your wallet first" in rewards.buy(ref, r["id"], 8, "Bob", confirm=True)
    assert rewards.buy(ref, r["id"], 7, "Ann", confirm=True).startswith("Done!")
    assert RewardRedemption.query.one().wallet == "0xabc"
    csv = env.api("get", "/redemptions.csv")
    assert csv.status_code == 200 and "0xabc" in csv.get_data(as_text=True)


def test_giveaway_entry_reward(env):
    g = Giveaway(chat_id=CHAT, bot_key=env.bot_key, prize="Nitro", winner_count=1, status="active",
                 ends_at=datetime.utcnow() + timedelta(days=1))
    db.session.add(g)
    db.session.commit()
    r = add(env, kind="giveaway", giveaway_id=g.id, cost=50)
    ref = env.ref()
    assert rewards.buy(ref, r["id"], 7, "Ann", confirm=True).startswith("Done!")
    assert GiveawayEntry.query.filter_by(giveaway_id=g.id, user_id=7).count() == 1
    assert rewards.buy(ref, r["id"], 7, "Ann", confirm=True) == "You're already in that giveaway."
    assert rewards.balance(ref, 7)[0] == 950
    g.status = "ended"
    db.session.commit()
    assert rewards.buy(ref, r["id"], 8, "Bob", confirm=True) == "That giveaway is over."


def test_approved_giveaway_that_ended_gives_points_back(env):
    g = Giveaway(chat_id=CHAT, bot_key=env.bot_key, prize="Nitro", winner_count=1, status="active",
                 ends_at=datetime.utcnow() + timedelta(days=1))
    db.session.add(g)
    db.session.commit()
    r = add(env, kind="giveaway", giveaway_id=g.id, cost=50, needs_approval=True)
    rewards.buy(env.ref(), r["id"], 7, "Ann", confirm=True)
    g.status = "ended"
    db.session.commit()
    x = env.api("get").get_json()["redemptions"][0]
    res = env.api("post", f"/redemptions/{x['id']}", decision="approve").get_json()
    assert "given back" in res["warning"]
    assert rewards.balance(env.ref(), 7)[0] == 1000


def test_shop_message_is_posted_replaced_and_refreshed(env):
    assert env.api("post", "/shop").status_code == 409             # nothing to sell yet
    r = add(env, stock=2)
    assert env.api("post", "/shop").status_code == 201
    msg = env.sent[-1]
    assert "Shoutout" in msg["text"] and msg["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == f"rw:{r['id']}"
    assert msg["reply_markup"]["inline_keyboard"][-1][0]["callback_data"] == "rw:me"
    env.api("post", "/shop")
    assert env.deleted == [601]
    rewards.buy(env.ref(), r["id"], 7, "Ann", confirm=True)
    assert "1 left" in env.edits[-1]["text"]
    assert env.api("get").get_json()["shop"]["posted"] is True


def test_deleted_rewards_leave_the_shop_but_keep_history(env):
    r = add(env, cost=10)
    rewards.buy(env.ref(), r["id"], 7, "Ann", confirm=True)
    assert env.api("delete", f"/{r['id']}").status_code == 200
    ov = env.api("get").get_json()
    assert ov["rewards"] == [] and len(ov["redemptions"]) == 1
    assert rewards.buy(env.ref(), r["id"], 7, "Ann", confirm=True) == "That reward isn't for sale any more."


def test_kill_switch(env, monkeypatch):
    r = add(env)
    monkeypatch.setenv("REWARDS_ENABLED", "0")
    assert rewards.buy(env.ref(), r["id"], 7, "Ann", confirm=True).startswith("The shop is closed")


def test_csv_cells_cannot_run_formulas():
    assert rewards._cell("=HYPERLINK(1)") == "'=HYPERLINK(1)"
    assert rewards._cell("@ann") == "'@ann"
    assert rewards._cell("Ann") == "Ann"


def test_retention_keeps_pending_and_per_member_limited_redemptions(env):
    from backend import retention
    free, once = add(env, name="Free", cost=1), add(env, name="Once", cost=1, per_member=1)
    old = datetime.utcnow() - timedelta(days=retention.AUDIT_DAYS + 5)
    with env.app.app_context():
        for rid, status in ((free["id"], "done"), (free["id"], "pending"), (once["id"], "done")):
            db.session.add(RewardRedemption(reward_id=rid, chat_id=CHAT, bot_key=env.bot_key, user_id="7",
                                            reward_name="x", cost=1, status=status, created_at=old))
        db.session.commit()
        where = next(t[3] for t in retention._TABLES if t[0] == "reward_redemptions")
        assert retention._prune_table("reward_redemptions", "created_at", retention.AUDIT_DAYS,
                                      extra_where=where, dry_run=False) == 1
        left = {(r.reward_id, r.status) for r in RewardRedemption.query.all()}
        assert left == {(free["id"], "pending"), (once["id"], "done")}


def test_a_linked_custom_bot_finds_the_official_page_shop(env, monkeypatch):
    """An official-page group run by a linked custom bot stores its shop under "official"."""
    from backend.models import RewardShop
    if env.kind != "official":
        pytest.skip("one run is enough")
    official = NS(chat_id=CHAT, bot_key="official", token=lambda: "4242:abc")
    legacy = NS(chat_id=CHAT, bot_key="bot:9", token=lambda: "4242:abc")
    monkeypatch.setattr(group_ref, "get", lambda chat, key: official if key == "official" else legacy)
    with env.app.app_context():
        db.session.add(RewardShop(chat_id=CHAT, bot_key="official", message_id=77))
        db.session.commit()
        assert rewards._press_ref(CHAT, "bot:9", 4242, 77) is official      # the shop message
        assert rewards._press_ref(CHAT, "bot:9", 4242, 78) is legacy        # another message
        assert rewards._press_ref(CHAT, "bot:9", 5555, 77) is legacy        # another bot's token
