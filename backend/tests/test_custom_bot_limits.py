"""One rule for who may connect or start their own bot, whichever way they try.

Run from the repo root:  python -m pytest backend/tests/test_custom_bot_limits.py
"""
import os
from datetime import datetime, timedelta

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-with-enough-length-1234")
os.environ.setdefault("ENCRYPTION_KEY", "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmE=")
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token
from sqlalchemy.pool import StaticPool

from backend import custom_bot_access as access
from backend import custom_bot_connect as cbc
from backend import custom_bot_lifecycle as lc
from backend import scheduler
from backend.assistant.hub_models import HubBotIdentity
from backend.bot_manager import bot_manager
from backend.models import Bot, CustomBot, CustomBotTrial, User, db
from backend.routes import admin as admin_routes
from backend.routes.billing import billing_bp
from backend.routes.bots import bots_bp
from backend.routes.custom_bots import custom_bots_bp
from backend.routes.hub import hub_bp


def token(n, secret="A"):
    return f"{n}:{secret * 35}"


@pytest.fixture()
def env(monkeypatch):
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", JWT_SECRET_KEY=os.environ["JWT_SECRET_KEY"],
                      JWT_TOKEN_LOCATION=["headers"], TESTING=True, SECRET_KEY="x",
                      SQLALCHEMY_ENGINE_OPTIONS={"poolclass": StaticPool,
                                                 "connect_args": {"check_same_thread": False}})
    db.init_app(app)
    JWTManager(app)
    for bp in (custom_bots_bp, bots_bp, hub_bp, billing_bp):
        app.register_blueprint(bp)
    running = set()
    monkeypatch.setenv("CUSTOM_BOT_TRIAL_GATE_ENABLED", "0")         # as in production
    monkeypatch.delenv("CUSTOM_BOT_TRIAL_ONE_BOT", raising=False)
    monkeypatch.setattr("backend.middleware.rate_limit._get_redis", lambda: None)
    monkeypatch.setattr("backend.middleware.rate_limit._fallback_check", lambda *a: True)
    monkeypatch.setattr("backend.platform_config.is_feature_enabled", lambda *a, **k: True)
    monkeypatch.setattr("backend.routes.billing.send_subscription_cancelled", lambda *a, **k: None)
    monkeypatch.setattr("backend.notifications.send_bot_added_notification", lambda *a, **k: None)
    monkeypatch.setattr(cbc, "check_token", lambda t: {"username": f"bot{cbc.telegram_id(t)}_bot", "first_name": "B"})
    monkeypatch.setattr(bot_manager, "start_bot", lambda i, t, a: running.add(i) or True)
    monkeypatch.setattr(bot_manager, "restart_bot", lambda i, t, a: running.add(i) or True)
    monkeypatch.setattr(bot_manager, "stop_bot", lambda i: running.discard(i) or True)
    monkeypatch.setattr(lc, "DRY_RUN", False)
    for name in ("_send_dm", "_send_email", "_send_inapp"):
        monkeypatch.setattr(lc, name, lambda *a, **k: None)
    with app.app_context():
        db.create_all()
        client = app.test_client()

        def user(name, tier="pro", trial=False, **extra):
            u = User(email=f"{name}@x.io", full_name=name, auth_provider="email", subscription_tier=tier,
                     trial_used=trial, trial_ends_at=datetime.utcnow() + timedelta(days=9) if trial else None, **extra)
            db.session.add(u)
            db.session.commit()
            return u

        def call(u, method, path, body=None):
            hdr = {"Authorization": "Bearer " + create_access_token(identity=str(u.id))}
            r = getattr(client, method)(path, headers=hdr, json=body if body is not None else {})
            return r.status_code, r.get_json()

        yield type("Env", (), {"app": app, "user": staticmethod(user), "call": staticmethod(call), "running": running})
        db.session.remove()


DOORS = [("/api/custom-bots", "bot_token"), ("/api/bots", "bot_token"), ("/api/hub/bots", "telegram_bot_token")]


@pytest.mark.parametrize("path,field", DOORS)
def test_a_trial_gets_one_bot_through_every_door(env, path, field):
    u = env.user("t", trial=True)
    assert env.call(u, "post", path, {field: token(111)})[0] == 201
    assert (Bot.query.count(), CustomBot.query.count(), HubBotIdentity.query.count()) == (1, 1, 1)
    assert len(env.running) == 1
    for other, f in DOORS:
        status, body = env.call(u, "post", other, {f: token(222)})
        assert status in (402, 403) and body["code"] == "TRIAL_BOT_USED", other
    assert CustomBot.query.count() == 1


def test_deleting_the_bot_does_not_give_another_trial(env):
    u = env.user("t", trial=True)
    env.call(u, "post", "/api/custom-bots", {"bot_token": token(111)})
    assert env.call(u, "delete", f"/api/custom-bots/{CustomBot.query.one().id}")[0] == 200
    assert (Bot.query.count(), CustomBot.query.count(), env.running) == (0, 0, set())
    assert env.call(u, "get", "/api/custom-bots")[1]["slots"]["reconnect_only"] is True
    assert env.call(u, "post", "/api/custom-bots", {"bot_token": token(222)})[1]["code"] == "TRIAL_BOT_USED"
    assert env.call(u, "post", "/api/custom-bots", {"bot_token": token(111, "B")})[0] == 201    # same bot, new token


def test_a_bot_is_tried_once_across_accounts_but_paying_always_works(env):
    first, second, payer = env.user("a", trial=True), env.user("b", trial=True), env.user(
        "c", subscription_expires=datetime.utcnow() + timedelta(days=20))
    env.call(first, "post", "/api/custom-bots", {"bot_token": token(111)})
    env.call(first, "delete", f"/api/custom-bots/{CustomBot.query.one().id}")
    db.session.delete(first)                         # even when the first account is gone
    db.session.commit()
    assert env.call(second, "post", "/api/custom-bots", {"bot_token": token(111)})[1]["code"] == "BOT_ALREADY_TRIED"
    for n in (111, 222, 333):
        assert env.call(payer, "post", "/api/custom-bots", {"bot_token": token(n)})[0] == 201
    assert env.call(payer, "post", "/api/custom-bots", {"bot_token": token(444)})[1]["code"] == "PLAN_LIMIT"
    assert CustomBotTrial.query.count() == 1


def test_a_trial_that_just_ended_does_not_count_as_paid(env):
    u = env.user("t", trial=True)
    u.trial_ends_at = datetime.utcnow() - timedelta(hours=3)          # the nightly job has not run yet
    db.session.commit()
    assert access.custom_bot_allowance(u) == (1, "trial")


def test_an_admin_grant_works_after_the_trial_and_gives_a_new_chance(env):
    u = env.user("t", tier="free")
    db.session.add(CustomBotTrial(telegram_bot_id="111", user_id=u.id))
    u.custom_bot_trial_ends_at = datetime.utcnow() + timedelta(days=7)
    db.session.commit()
    assert env.call(u, "post", "/api/custom-bots", {"bot_token": token(222)})[0] == 201
    assert env.call(u, "post", "/api/custom-bots", {"bot_token": token(333)})[1]["code"] == "TRIAL_BOT_USED"


def test_the_switches_still_work(env, monkeypatch):
    u = env.user("t", trial=True)
    monkeypatch.setenv("CUSTOM_BOT_TRIAL_ONE_BOT", "0")
    assert access.custom_bot_allowance(u)[0] == 3
    monkeypatch.setenv("CUSTOM_BOT_TRIAL_GATE_ENABLED", "1")
    assert access.custom_bot_allowance(u) == (0, "free_trial")


def paused_bot(env, u):
    env.call(u, "post", "/api/custom-bots", {"bot_token": token(111)})
    cb = CustomBot.query.filter_by(owner_user_id=u.id).one()
    cb.pause_reason = "trial_expired"
    lc.pause_custom_bot(cb)
    return cb, Bot.query.filter_by(user_id=u.id).one()


def test_the_power_button_cannot_switch_a_paused_bot_back_on_for_free(env):
    u = env.user("t", trial=True)
    cb, record = paused_bot(env, u)
    u.subscription_tier, u.trial_ends_at = "free", None
    db.session.commit()
    assert env.call(u, "post", f"/api/bots/{record.id}/toggle")[0] == 403
    assert env.call(u, "post", f"/api/custom-bots/{cb.id}/reactivate")[0] == 403
    assert env.call(u, "post", "/api/custom-bots", {"bot_token": token(111)})[0] == 403
    assert env.running == set()
    u.subscription_tier, u.subscription_expires = "pro", datetime.utcnow() + timedelta(days=30)
    db.session.commit()
    assert env.call(u, "post", f"/api/bots/{record.id}/toggle")[0] == 200
    assert (cb.status, cb.pause_reason, len(env.running)) == ("active", None, 1)


def test_a_new_token_for_a_paused_bot_does_not_start_it(env):
    u = env.user("t", subscription_expires=datetime.utcnow() + timedelta(days=30))
    cb, record = paused_bot(env, u)
    assert env.call(u, "post", "/api/custom-bots", {"bot_token": token(111, "B")})[1]["bot"]["status"] == "paused"
    assert env.running == set() and record.get_token() == token(111, "B") and Bot.query.count() == 1


def test_an_owner_can_stop_and_start_a_running_bot(env):
    u = env.user("t", trial=True)
    env.call(u, "post", "/api/custom-bots", {"bot_token": token(111)})
    path = f"/api/bots/{Bot.query.one().id}/toggle"
    assert env.call(u, "post", path)[1]["is_active"] is False
    assert env.call(u, "post", path)[1]["is_active"] is True and len(env.running) == 1


def test_removing_in_echo_and_connecting_again_really_starts_it(env):
    u = env.user("t", trial=True)
    env.call(u, "post", "/api/hub/bots", {"telegram_bot_token": token(111)})
    assert env.call(u, "delete", f"/api/hub/bots/{HubBotIdentity.query.one().id}")[0] == 200
    assert env.running == set() and access.decide(u)["used"] == 0
    assert env.call(u, "post", "/api/hub/bots", {"telegram_bot_token": token(111)})[0] == 201
    assert CustomBot.query.one().status == "active" and Bot.query.one().is_active and len(env.running) == 1


def test_another_account_cannot_take_a_connected_bot(env):
    a = env.user("a", subscription_expires=datetime.utcnow() + timedelta(days=30))
    b = env.user("b", subscription_expires=datetime.utcnow() + timedelta(days=30))
    env.call(a, "post", "/api/custom-bots", {"bot_token": token(111)})
    for path, field in DOORS:
        assert env.call(b, "post", path, {field: token(111)})[0] == 409, path
    assert HubBotIdentity.query.filter_by(user_id=b.id).count() == 0


def test_cancelling_a_trial_starts_the_reminders(env):
    u = env.user("t", trial=True)
    env.call(u, "post", "/api/custom-bots", {"bot_token": token(111)})
    assert env.call(u, "delete", "/api/billing/subscription")[0] == 200
    assert CustomBot.query.one().pause_reason == "trial_expired"


def test_plans_end_on_their_real_date(env, monkeypatch):
    now = datetime.utcnow()
    monkeypatch.setattr("backend.app.create_app", lambda *a, **k: env.app)
    referral = env.user("r", subscription_expires=now - timedelta(days=8))            # no grace date was ever set
    extended = env.user("e", subscription_expires=now + timedelta(days=20),
                        subscription_grace_until=now - timedelta(days=1))             # extended after an old payment
    recent = env.user("n", subscription_expires=now - timedelta(days=2))
    env.call(referral, "post", "/api/custom-bots", {"bot_token": token(111)})
    ids = [u.id for u in (referral, extended, recent)]
    scheduler.downgrade_expired_subscriptions()
    db.session.expire_all()
    assert [db.session.get(User, i).subscription_tier for i in ids] == ["free", "pro", "pro"]
    assert CustomBot.query.one().pause_reason == "subscription_expired"


def test_a_granted_trial_protects_the_bot_when_the_signup_trial_ends(env, monkeypatch):
    monkeypatch.setattr("backend.notifications.send_subscription_expired", lambda *a, **k: None)
    u = env.user("t", trial=True)
    env.call(u, "post", "/api/custom-bots", {"bot_token": token(111)})
    u.trial_ends_at, u.custom_bot_trial_ends_at = datetime.utcnow() - timedelta(days=1), datetime.utcnow() + timedelta(days=3)
    db.session.commit()
    scheduler.expire_trials()
    assert u.subscription_tier == "free" and CustomBot.query.one().pause_reason is None
    u.custom_bot_trial_ends_at = datetime.utcnow() - timedelta(minutes=1)
    db.session.commit()
    scheduler.expire_trials()
    assert CustomBot.query.one().pause_reason == "trial_expired"


def test_admin_disable_stops_the_bot_and_enable_needs_a_plan(env):
    u = env.user("t", trial=True)
    env.call(u, "post", "/api/custom-bots", {"bot_token": token(111)})
    cb = CustomBot.query.one()
    raw = lambda fn: fn.__wrapped__.__wrapped__ if hasattr(fn.__wrapped__, "__wrapped__") else fn.__wrapped__
    with env.app.test_request_context(method="POST"):
        disable, enable = raw(admin_routes.admin_disable_custom_bot), raw(admin_routes.admin_enable_custom_bot)
        disable(cb.id)
        assert cb.status == "inactive" and env.running == set()
        assert env.call(u, "post", f"/api/bots/{Bot.query.one().id}/toggle")[0] == 403
        u.subscription_tier, u.trial_ends_at = "free", None
        db.session.commit()
        assert enable(cb.id)[1] == 409
        u.subscription_tier = "enterprise"
        db.session.commit()
        enable(cb.id)
        assert cb.status == "active" and len(env.running) == 1


def test_bots_tried_before_the_rule_are_noted_once(env):
    u = env.user("t", trial=True)
    env.call(u, "post", "/api/custom-bots", {"bot_token": token(111)})
    CustomBotTrial.query.delete()
    db.session.commit()
    assert (cbc.remember_past_trials(), cbc.remember_past_trials()) == (1, 0)
    assert CustomBotTrial.query.one().telegram_bot_id == "111"


# ── Choosing which bots run on a smaller plan ────────────────────────────────

def five_bots(env):
    """Enterprise with five bots, then a move to Pro (three)."""
    u = env.user("e", tier="enterprise", subscription_expires=datetime.utcnow() + timedelta(days=30))
    for n in (111, 222, 333, 444, 555):
        assert env.call(u, "post", "/api/custom-bots", {"bot_token": token(n)})[0] == 201
    u.subscription_tier = "pro"
    db.session.commit()
    return u, [b.id for b in CustomBot.query.order_by(CustomBot.id)]


def active_ids():
    return [b.id for b in CustomBot.query.filter_by(status="active").order_by(CustomBot.id)]


def test_the_owner_picks_which_bots_keep_running(env):
    u, ids = five_bots(env)
    status, body = env.call(u, "put", "/api/custom-bots/running", {"bot_ids": ids[2:]})
    assert status == 200 and len(body["paused"]) == 2 and active_ids() == ids[2:] and len(env.running) == 3
    assert {b.pause_reason for b in CustomBot.query.filter_by(status="paused")} == {"plan_limit"}
    lc.run_lifecycle_tick(env.app)                       # paused by choice: no reminders, no delete
    assert CustomBot.query.count() == 5 and active_ids() == ids[2:]
    status, body = env.call(u, "put", "/api/custom-bots/running", {"bot_ids": ids[:3]})      # swap later
    assert status == 200 and len(body["started"]) == 2 and active_ids() == ids[:3] and len(env.running) == 3
    assert env.call(u, "post", f"/api/custom-bots/{ids[4]}/reactivate")[0] == 403


def test_a_bad_choice_changes_nothing(env):
    u, ids = five_bots(env)
    other = env.user("o", subscription_expires=datetime.utcnow() + timedelta(days=30))
    for who, choice in ((u, ids[:4]), (u, []), (u, None), (u, "1"), (u, [True]), (u, [ids[0], 9999]), (other, ids[:1])):
        assert env.call(who, "put", "/api/custom-bots/running", {"bot_ids": choice})[0] in (400, 403), choice
    assert env.call(u, "put", "/api/custom-bots/running", [1])[0] == 400
    u.subscription_tier = "free"
    db.session.commit()
    assert env.call(u, "put", "/api/custom-bots/running", {"bot_ids": ids[:1]})[0] == 403
    assert active_ids() == ids and len(env.running) == 5


def test_a_bot_that_will_not_start_is_reported(env, monkeypatch):
    u, ids = five_bots(env)
    env.call(u, "put", "/api/custom-bots/running", {"bot_ids": ids[:3]})
    monkeypatch.setattr(bot_manager, "start_bot", lambda *a: False)
    status, body = env.call(u, "put", "/api/custom-bots/running", {"bot_ids": ids[1:4]})
    assert status == 200 and len(body["failed"]) == 1 and active_ids() == ids[1:3]


# ── Bots whose owner's plan ended without a record, and the funnel ───────────

def test_a_bot_running_for_free_without_a_record_gets_the_full_warning(env):
    lapsed, paying = env.user("t", trial=True), env.user("p", subscription_expires=datetime.utcnow() + timedelta(days=30))
    env.call(lapsed, "post", "/api/custom-bots", {"bot_token": token(111)})
    env.call(paying, "post", "/api/custom-bots", {"bot_token": token(222)})
    lapsed.subscription_tier, lapsed.trial_ends_at = "free", None
    db.session.commit()
    lc.run_lifecycle_tick(env.app)
    a, b = CustomBot.query.order_by(CustomBot.id).all()
    assert (a.status, a.pause_reason, b.pause_reason) == ("active", "trial_expired", None)
    assert lapsed.custom_bot_reminded_at is not None and len(env.running) == 2
    a.grace_started_at = datetime.utcnow() - timedelta(days=1, hours=1)
    db.session.commit()
    lc.run_lifecycle_tick(env.app)
    assert a.status == "active"                                      # day 1: a reminder only
    a.grace_started_at = datetime.utcnow() - timedelta(days=3, hours=1)
    db.session.commit()
    lc.run_lifecycle_tick(env.app)
    assert (a.status, b.status, len(env.running)) == ("paused", "active", 1)


def test_the_funnel_counts_what_came_after_the_reminder(env):
    from backend.custom_bot_funnel import funnel
    from backend.models import Group, PaymentHistory
    now = datetime.utcnow()
    people = {n: env.user(n, trial=True) for n in ("only_trial", "connected", "paid", "moved", "nothing", "early", "gift")}
    env.user("never_trial", tier="free")
    for i, n in enumerate(("connected", "paid", "moved", "nothing", "early", "gift")):
        env.call(people[n], "post", "/api/custom-bots", {"bot_token": token(100 + i)})
    for n in ("paid", "moved", "nothing", "gift"):
        people[n].custom_bot_reminded_at = now - timedelta(days=2)
    pay = lambda n, cents, when: db.session.add(PaymentHistory(
        user_id=people[n].id, provider="nowpayments", plan="pro", amount_usd=cents, status="confirmed", confirmed_at=when))
    pay("paid", 900, now)
    pay("nothing", 900, now - timedelta(days=5))         # before the reminder: not its result
    pay("early", 900, now)
    pay("gift", 0, now)
    twin = Bot.query.filter_by(user_id=people["moved"].id).one()
    db.session.add(Group(bot_id=twin.id, telegram_group_id="-1", moved_to_official_at=now))
    people["only_trial"].created_at = now - timedelta(days=60)
    db.session.commit()
    f = funnel()
    assert (f["trial"], f["connected"], f["reminded"]) == (7, 6, 4)
    assert (f["paid"], f["moved"], f["no_action"], f["paid_without_reminder"]) == (1, 1, 2, 1)
    assert funnel(30)["trial"] == 6
