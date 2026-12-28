"""Moving a custom bot's groups to the official bot, and the trial-end reminders going live.

Run from the repo root:  python -m pytest backend/tests/test_official_move.py
"""
import asyncio
import os
from types import SimpleNamespace as NS
from datetime import datetime, timedelta

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-with-enough-length-1234")
os.environ.setdefault("ENCRYPTION_KEY", "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmE=")
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
from flask import Flask
from sqlalchemy.pool import StaticPool

from backend import custom_bot_lifecycle as lc
from backend import official_move as mv
from backend.bot_links import reconcile_custom_bots, resolve_connected_groups
from backend.config import Config
from backend.models import (AutoResponse, Bot, CustomBot, CustomBotLifecycleStage, Group, KnowledgeDocument, Member,
                            OfficialMember, OfficialScheduledMessage, ScheduledMessage, TelegramGroup, User, db)
import backend.assistant.hub_models  # noqa: F401

A, B = "-1001", "-1002"


@pytest.fixture()
def env(monkeypatch):
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", TESTING=True, SECRET_KEY="x",
                      SQLALCHEMY_ENGINE_OPTIONS={"poolclass": StaticPool,
                                                 "connect_args": {"check_same_thread": False}})
    db.init_app(app)
    monkeypatch.setattr(Config, "TELEGRAM_BOT_TOKEN", "999:x")
    monkeypatch.delenv("CUSTOM_BOT_LIFECYCLE_DELETE_ENABLED", raising=False)
    mv.MOVED.clear()
    sent, telegram = [], {}
    monkeypatch.setattr(lc, "DRY_RUN", False)
    monkeypatch.setattr(lc, "_send_dm", lambda bot, user, copy: None)
    monkeypatch.setattr(lc, "_send_email", lambda user, copy: sent.append(copy["email_subject"]))
    monkeypatch.setattr(lc, "_send_inapp", lambda user, copy, stage: None)
    monkeypatch.setattr(mv, "_member_status", lambda chat, uid: telegram.get((chat, str(uid))))
    with app.app_context():
        db.create_all()
        u = User(email="o@x.io", full_name="Owner", auth_provider="email", telegram_user_id="42",
                 subscription_tier="free")
        db.session.add(u)
        db.session.flush()
        twin = Bot(user_id=u.id, bot_username="acme_bot", bot_name="Acme", bot_token="x", is_active=True)
        cb = CustomBot(owner_user_id=u.id, bot_username="acme_bot", bot_token_encrypted="x", status="active",
                       pause_reason="trial_expired", grace_started_at=datetime.utcnow() - timedelta(days=30))
        db.session.add_all([twin, cb])
        db.session.flush()
        for chat in (A, B):
            db.session.add(Group(bot_id=twin.id, telegram_group_id=chat, group_name=f"G{chat}", timezone="Asia/Karachi",
                                 settings={"welcome": {"enabled": True, "message": "Hi from Acme"}}))
        db.session.commit()
        yield {"user": u, "bot": cb, "twin": twin, "sent": sent, "tg": telegram}
        db.session.remove()
        db.drop_all()


def group(chat):
    return Group.query.filter_by(telegram_group_id=chat).first()


def official(chat):
    return TelegramGroup.query.filter_by(telegram_group_id=chat).first()


def bot_is_admin(env, *chats, owner_admin=True):
    for c in chats:
        env["tg"][(c, "999")] = "administrator"
        if owner_admin:
            env["tg"][(c, "42")] = "creator"


# ── Moving ───────────────────────────────────────────────────────────────────

def test_one_group_moves_with_its_setup_and_the_bot_keeps_running_the_other(env):
    g = group(A)
    db.session.add_all([
        Member(group_id=g.id, telegram_user_id="7", xp=900, level=5, username="sam"),
        AutoResponse(group_id=g.id, trigger_text="price", response_text="9"),
        KnowledgeDocument(group_id=g.id, filename="faq.txt", file_type="txt", content_text="x"),
        ScheduledMessage(group_id=g.id, title="t", message_text="hello", repeat_interval=60,
                         send_at=datetime.utcnow() - timedelta(minutes=90)),
        ScheduledMessage(group_id=g.id, title="old", message_text="missed",
                         send_at=datetime.utcnow() - timedelta(days=2)),
    ])
    db.session.commit()
    bot_is_admin(env, A)
    out = mv.request_move(env["bot"], env["user"])
    assert {r["telegram_group_id"]: r["state"] for r in out["groups"]} == {A: "moved", B: "add_bot"}
    tg = official(A)
    assert (tg.linked_via_bot_type, tg.linked_bot_id, tg.owner_user_id, tg.bot_status) == \
        ("official", None, env["user"].id, "active")
    assert tg.settings["welcome"]["message"] == "Hi from Acme" and tg.timezone == "Asia/Karachi"
    m = OfficialMember.query.filter_by(telegram_group_id=A).one()
    assert (m.xp, m.level, m.username) == (900, 5, "sam")
    assert AutoResponse.query.filter_by(telegram_group_id=A).count() == 1
    assert KnowledgeDocument.query.filter_by(telegram_group_id=A).count() == 1
    s = OfficialScheduledMessage.query.filter_by(telegram_group_id=A).one()     # the missed one is not posted late
    assert s.title == "t" and s.send_at > datetime.utcnow()
    assert (env["twin"].id, A) in mv.MOVED and (env["twin"].id, B) not in mv.MOVED
    assert env["bot"].status == "active"
    assert [x["telegram_group_id"] for x in resolve_connected_groups(env["bot"])] == [B]


def test_the_startup_repair_does_not_undo_a_move(env):
    bot_is_admin(env, A)
    mv.request_move(env["bot"], env["user"])
    reconcile_custom_bots(db)
    assert official(A).linked_via_bot_type == "official"


def test_the_bot_pauses_when_its_last_group_has_moved(env):
    bot_is_admin(env, A, B)
    assert mv.request_move(env["bot"], env["user"])["all_moved"]
    assert env["bot"].status == "paused" and env["twin"].is_active is False


def test_having_a_bot_in_a_group_does_not_give_you_the_group(env):
    bot_is_admin(env, A, owner_admin=False)
    # What the startup repair writes for any group a custom bot was ever in.
    db.session.add(TelegramGroup(telegram_group_id=A, title="g", owner_user_id=env["user"].id,
                                 linked_via_bot_type="custom", linked_bot_id=env["bot"].id, settings={}))
    db.session.commit()
    assert mv.request_move(env["bot"], env["user"])["groups"][0]["state"] == "needs_telegram"
    env["tg"][(A, "42")] = "member"
    assert mv.request_move(env["bot"], env["user"])["groups"][0]["state"] == "needs_telegram"
    assert group(A).moved_to_official_at is None


def test_a_group_of_another_account_is_left_alone(env):
    other = User(email="z@x.io", full_name="Z", auth_provider="email")
    db.session.add(other)
    db.session.flush()
    db.session.add(TelegramGroup(telegram_group_id=A, title="g", owner_user_id=other.id, settings={}))
    db.session.commit()
    bot_is_admin(env, A)
    assert mv.request_move(env["bot"], env["user"])["groups"][0]["state"] == "other_account"
    assert official(A).owner_user_id == other.id


def test_adding_the_official_bot_moves_only_groups_the_owner_asked_for(env):
    db.session.add(TelegramGroup(telegram_group_id=A, title="g", owner_user_id=env["user"].id, settings={}))
    db.session.commit()
    assert mv.finish_group(A, env["user"].id) is False
    group(A).move_requested_at = datetime.utcnow()
    db.session.commit()
    assert mv.finish_group(A, env["user"].id + 1) is False
    assert mv.finish_group(A, env["user"].id) is True
    assert mv.finish_group(A, env["user"].id) is False


def swapped_by_hand(env, monkeypatch, chat=A, own="left", owner_admin=True):
    monkeypatch.setattr(Bot, "get_token", lambda self: "555:tok")
    db.session.add(TelegramGroup(telegram_group_id=chat, title="g", owner_user_id=env["user"].id,
                                 linked_via_bot_type="custom", linked_bot_id=env["bot"].id, settings={}))
    db.session.commit()
    bot_is_admin(env, chat, owner_admin=owner_admin)
    env["tg"][(chat, "555")] = own


def test_swapping_the_bots_by_hand_keeps_the_setup_and_survives_a_restart(env, monkeypatch):
    swapped_by_hand(env, monkeypatch)
    assert mv.adopt_if_replaced(A, env["user"].id) is True
    reconcile_custom_bots(db)
    tg = official(A)
    assert (tg.linked_via_bot_type, tg.linked_bot_id) == ("official", None)
    assert tg.settings["welcome"]["message"] == "Hi from Acme"
    assert env["bot"].status == "active"                       # their own bot is not paused
    assert mv.adopt_if_replaced(A, env["user"].id) is False    # once


@pytest.mark.parametrize("own", ["administrator", "member", None])
def test_a_custom_bot_still_in_the_group_or_unknown_keeps_it(env, monkeypatch, own):
    swapped_by_hand(env, monkeypatch, own=own)
    assert mv.adopt_if_replaced(A, env["user"].id) is False
    assert group(A).moved_to_official_at is None and group(A).move_requested_at is None


def test_a_swap_needs_proof_that_the_group_is_theirs(env, monkeypatch):
    swapped_by_hand(env, monkeypatch, owner_admin=False)
    assert mv.adopt_if_replaced(A, env["user"].id) is False


def test_a_swap_that_cannot_finish_leaves_no_move_request_behind(env, monkeypatch):
    swapped_by_hand(env, monkeypatch)
    CustomBot.query.delete()
    db.session.commit()
    assert mv.adopt_if_replaced(A, env["user"].id) is False
    assert group(A).move_requested_at is None and group(A).moved_to_official_at is None


def test_every_old_bot_lets_go_of_a_swapped_group(env, monkeypatch):
    old = Bot(user_id=env["user"].id, bot_username="old_bot", bot_name="Old", bot_token="y", is_active=False)
    db.session.add_all([old, CustomBot(owner_user_id=env["user"].id, bot_username="old_bot",
                                       bot_token_encrypted="y", status="paused")])
    db.session.flush()
    db.session.add(Group(bot_id=old.id, telegram_group_id=A, group_name="GA", settings={}))
    db.session.commit()
    swapped_by_hand(env, monkeypatch)
    assert mv.adopt_if_replaced(A, env["user"].id) is True
    reconcile_custom_bots(db)
    assert official(A).linked_via_bot_type == "official"
    assert official(A).settings["welcome"]["message"] == "Hi from Acme"


def test_a_stopped_bot_that_is_still_in_the_group_keeps_it(env, monkeypatch):
    swapped_by_hand(env, monkeypatch, own="administrator")
    env["twin"].is_active = False
    db.session.commit()
    assert mv.adopt_if_replaced(A, env["user"].id) is False
    env["bot"].status = "paused"                               # Reactivate returns the groups, so this one may go
    db.session.commit()
    assert mv.adopt_if_replaced(A, env["user"].id) is True


def set_up_on_the_official_bot(env):
    from backend.group_defaults import get_group_default_settings
    s = get_group_default_settings()
    s["welcome"]["message"] = "New text"
    tg = official(A)
    tg.settings = s
    g = group(A)
    g.settings = {"welcome": {"message": "Old text"}, "levels": {"enabled": False, "marker": 1}}
    db.session.add_all([AutoResponse(telegram_group_id=A, trigger_text="new", response_text="1"),
                        AutoResponse(group_id=g.id, trigger_text="old", response_text="1")])
    db.session.commit()


def test_a_bot_that_left_long_ago_does_not_overwrite_newer_settings(env, monkeypatch):
    swapped_by_hand(env, monkeypatch)
    set_up_on_the_official_bot(env)
    assert mv.adopt_if_replaced(A, env["user"].id) is True
    s = official(A).settings
    assert s["welcome"]["message"] == "New text"
    assert s["levels"]["marker"] == 1                          # never set up on the official bot: filled in
    assert [a.trigger_text for a in AutoResponse.query.filter_by(telegram_group_id=A)] == ["new"]


@pytest.mark.parametrize("noted", [True, False])
def test_a_bot_that_just_left_brings_its_settings(env, monkeypatch, noted):
    swapped_by_hand(env, monkeypatch)
    set_up_on_the_official_bot(env)
    if noted:                                                  # own bot removed first, the official one added after
        mv.note_left(A, env["twin"].id)
    assert mv.adopt_if_replaced(A, env["user"].id, just_left=not noted) is True
    assert official(A).settings["welcome"]["message"] == "Old text"


def update(old=None, new=None, text=None, sender=42):
    change = NS(old_chat_member=NS(status=old), new_chat_member=NS(status=new)) if new else None
    return NS(my_chat_member=change, message=NS(text=text) if text else None, effective_user=NS(id=sender))


@pytest.mark.parametrize("upd, official_admin, back", [
    (update("left", "administrator"), True, True),
    (update("member", "administrator"), True, True),
    (update("left", "member"), True, False),                   # anyone can add a bot
    (update("administrator", "administrator"), True, False),   # only its rights changed
    (update(text="hello"), False, False),
    (update(text="/linkgroup"), True, False),                  # meant for the official bot
    (update(text="/linkgroup"), False, True),
    (update(text="/linkgroup@Acme_Bot"), True, True),
    (update(text="/linkgroup@telegizer_bot"), False, False),
    (update(text="/linkgroup@acme_bot", sender=7), True, False),
])
def test_putting_the_own_bot_back_returns_the_group(env, monkeypatch, upd, official_admin, back):
    from flask import current_app
    from backend import bot_manager as bm
    swapped_by_hand(env, monkeypatch)
    assert mv.adopt_if_replaced(A, env["user"].id) is True
    if not official_admin:
        env["tg"].pop((A, "999"))
    runner = NS(bot_id=env["twin"].id, app_context=current_app._get_current_object())
    cls = next(c for c in vars(bm).values() if isinstance(c, type) and hasattr(c, "_takes_back"))
    got = asyncio.run(cls._takes_back(runner, upd, NS(bot=NS(username="acme_bot")), int(A)))
    db.session.expire_all()
    assert got is back and ((env["twin"].id, A) not in mv.MOVED) is back
    assert (group(A).moved_to_official_at is None) is back
    assert official(A).linked_via_bot_type == ("custom" if back else "official")
    assert group(B).moved_to_official_at is None


def test_a_group_someone_else_runs_now_is_not_taken_back(env, monkeypatch):
    swapped_by_hand(env, monkeypatch)
    assert mv.adopt_if_replaced(A, env["user"].id) is True
    other = User(email="z@x.io", full_name="Z", auth_provider="email")
    db.session.add(other)
    db.session.flush()
    official(A).owner_user_id = other.id
    db.session.commit()
    assert mv.takes_back(env["twin"].id, A) is False
    assert (env["twin"].id, A) in mv.MOVED and official(A).owner_user_id == other.id


def test_kill_switch(env, monkeypatch):
    monkeypatch.setenv("CUSTOM_BOT_MOVE_ENABLED", "0")
    group(A).move_requested_at = datetime.utcnow()
    assert mv.overview(env["bot"])["enabled"] is False and mv.finish_group(A, env["user"].id) is False


def test_reactivating_takes_the_groups_back_with_new_xp(env, monkeypatch):
    db.session.add_all([Member(group_id=group(A).id, telegram_user_id="7", xp=100, level=2),
                        ScheduledMessage(group_id=group(A).id, title="t", message_text="hello",
                                         send_at=datetime.utcnow() + timedelta(days=1))])
    db.session.commit()
    bot_is_admin(env, A, B)
    mv.request_move(env["bot"], env["user"])
    OfficialMember.query.filter_by(telegram_group_id=A).one().xp = 250
    db.session.commit()
    from backend.bot_manager import bot_manager
    monkeypatch.setattr(bot_manager, "start_bot", lambda *a: True)
    monkeypatch.setattr(Bot, "get_token", lambda self: "t")
    assert lc.reactivate_custom_bot(env["bot"], None)
    assert Member.query.filter_by(group_id=group(A).id).one().xp == 250
    assert (official(A).linked_via_bot_type, official(A).linked_bot_id) == ("custom", env["bot"].id)
    assert OfficialScheduledMessage.query.filter_by(is_sent=False).count() == 0
    assert not mv.MOVED and env["bot"].pause_reason is None


# ── Reminders ────────────────────────────────────────────────────────────────

def spend_stages(bot, *stages):
    for s in stages:
        db.session.add(CustomBotLifecycleStage(bot_id=bot.id, stage=s))
    db.session.commit()


def tick(days=0):
    lc._run_grace_and_retention(datetime.utcnow() + timedelta(days=days))


def test_a_lapse_seen_only_by_the_dry_run_starts_over_with_a_message(env):
    spend_stages(env["bot"], "day_0", "day_1", "day_3")
    tick()
    assert env["sent"] == ["@acme_bot pauses in 3 days"] and env["bot"].status == "active"
    tick(0.5)
    assert len(env["sent"]) == 1
    tick(1.1)
    assert env["sent"][-1] == "@acme_bot pauses in 2 days" and env["bot"].status == "active"
    tick(3.1)
    assert env["sent"][-1] == "@acme_bot is paused" and env["bot"].status == "paused"
    tick(40)
    assert len(env["sent"]) == 3 and db.session.get(CustomBot, env["bot"].id)


def test_a_run_seconds_short_of_a_day_still_reminds_and_a_late_reminder_names_the_right_day(env):
    bot, sent = env["bot"], env["sent"]
    lc.claim_stage(bot.id, lc.LIVE_MARK)
    lc.claim_stage(bot.id, "day_0")

    def night(passed):
        bot.grace_started_at = datetime.utcnow() - passed
        db.session.commit()
        sent.clear()
        lc._run_grace_and_retention(datetime.utcnow())
        return list(sent), bot.status

    assert night(timedelta(hours=20)) == ([], "active")
    assert night(timedelta(days=1) - timedelta(seconds=17)) == (["@acme_bot pauses in 2 days"], "active")
    assert night(timedelta(days=2)) == ([], "active")
    CustomBotLifecycleStage.query.filter_by(bot_id=bot.id, stage="day_1").delete()
    assert night(timedelta(days=2) - timedelta(seconds=17)) == (["@acme_bot pauses tomorrow"], "active")
    assert night(timedelta(days=3) - timedelta(seconds=17)) == (["@acme_bot is paused"], "paused")


def test_a_missed_reminder_is_not_followed_by_the_pause_on_the_same_day(env):
    tick()
    tick(10)
    assert env["bot"].status == "active" and env["sent"][-1] == "@acme_bot pauses tomorrow"


def test_an_owner_who_renewed_is_never_paused(env):
    tick()
    env["user"].subscription_tier = "pro"
    db.session.commit()
    tick(10)
    assert env["bot"].status == "active" and env["bot"].pause_reason is None and len(env["sent"]) == 1
    assert CustomBotLifecycleStage.query.count() == 0


def test_a_dry_run_uses_nothing_up(env, monkeypatch):
    monkeypatch.setattr(lc, "DRY_RUN", True)
    tick()
    lc.start_grace_period(env["bot"], "trial_expired")
    assert CustomBotLifecycleStage.query.count() == 0 and env["sent"] == [] and env["bot"].status == "active"


def test_a_new_lapse_sends_the_first_message_once(env):
    env["bot"].pause_reason = env["bot"].grace_started_at = None
    db.session.commit()
    lc.start_grace_period(env["bot"], "trial_expired")
    tick()
    assert env["sent"] == ["@acme_bot pauses in 3 days"]


def test_messages_do_not_promise_what_we_do_not_do(env):
    for reason, stages in lc.STAGES.items():
        for stage in ["pre_2d", "pre_1d", "day_0"] + [s[0] for s in stages if s[0] not in lc.RETENTION_STAGES]:
            c = lc._copy_for(reason, stage, env["bot"], 2, 50)
            for wrong in ("renews", "card", "lose the leaderboard", "—"):
                assert wrong not in c["dm"], (reason, stage, wrong)
            assert "/lifecycle" in c["lifecycle_url"] and "@telegizer_bot" in c["dm"]
