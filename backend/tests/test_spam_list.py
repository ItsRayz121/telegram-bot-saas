"""Telegizer-wide spam list (spam_list.py).

Run from the repo root:  python -m pytest backend/tests/test_spam_list.py
"""
import asyncio
import os
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-with-enough-length-1234")
os.environ.setdefault("ENCRYPTION_KEY", "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmE=")
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token

from backend import group_ref, shared_bans, spam_list as sl
from backend.models import (db, AuditLog, Bot, BotEvent, Group, Member, OfficialMember, SpamListEntry,
                            SpamSignal, TelegramGroup, User)
import backend.assistant.hub_models  # noqa: F401
from backend.routes.spam_list import spam_list_bp

SPAMMER = 555
# chat -> owner index, settings
GROUPS = {
    "-101": (0, {}),                                    # owner A, takes part by default
    "-102": (0, {}),                                    # owner A again
    "-201": (1, {"spam_list": {"auto_ban": True}}),     # owner B, auto-ban on
    "-301": (2, {}),                                    # owner C
    "-401": (3, {"spam_list": {"enabled": False}}),     # owner D, opted out
}


def now(fn, entry_id):
    fn(entry_id)


@pytest.fixture()
def env(monkeypatch):
    for var in ("SPAM_LIST_ENABLED", "SPAM_LIST_MIN_OWNERS", "SHARED_BANS_ENABLED"):
        monkeypatch.delenv(var, raising=False)
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", JWT_SECRET_KEY=os.environ["JWT_SECRET_KEY"],
                      JWT_TOKEN_LOCATION=["headers"], TESTING=True, SECRET_KEY="x")
    db.init_app(app)
    JWTManager(app)
    app.register_blueprint(spam_list_bp)
    calls = []

    def fake_call(token, method, **p):
        calls.append((method, p["chat_id"], p["user_id"]))
        return True, True
    monkeypatch.setattr(group_ref, "telegram_call", fake_call)
    monkeypatch.setattr(sl, "PAUSE_SECONDS", 0)
    monkeypatch.setattr(sl, "_background", now)
    monkeypatch.setattr(shared_bans, "_background", lambda fn, row_id: None)
    sl._recent.clear()
    with app.app_context():
        db.create_all()
        owners = [User(email=f"{n}@x.io", full_name=n, auth_provider="email") for n in "abcde"]
        admin = User(email="admin@x.io", full_name="Admin", auth_provider="email", admin_role="moderator")
        db.session.add_all([*owners, admin])
        db.session.flush()
        for chat, (i, st) in GROUPS.items():
            db.session.add(TelegramGroup(telegram_group_id=chat, title=f"G{chat}", owner_user_id=owners[i].id,
                                         bot_status="active", settings=dict(st)))
        bot = Bot(user_id=owners[4].id, bot_username="e_bot", bot_token="x", is_active=True)
        bot.set_token("1:abc")
        db.session.add(bot)
        db.session.flush()
        custom = Group(bot_id=bot.id, telegram_group_id="-501", group_name="Custom",
                       settings={"spam_list": {"auto_ban": True}})
        db.session.add(custom)
        db.session.flush()
        # The bot knows the spammer as a member of these groups.
        for chat in ("-101", "-201", "-401"):
            db.session.add(OfficialMember(telegram_group_id=chat, telegram_user_id=str(SPAMMER)))
        db.session.add(Member(group_id=custom.id, telegram_user_id=str(SPAMMER)))
        db.session.commit()
        yield NS(app=app, calls=calls, owners=owners, admin=admin, bot_key=f"bot:{bot.id}", custom=custom)


def ban(chat, reason="AutoMod: promotional detection", bot_key="official", user=SPAMMER):
    shared_bans.on_ban(bot_key, chat, user, "@spammy", reason)


def three_owners():
    ban("-101")
    ban("-201", "spam links")
    ban("-301", "/ban scam")


def headers(user):
    return {"Authorization": f"Bearer {create_access_token(identity=str(user.id))}"}


def test_spam_reasons_are_told_apart():
    assert sl.spam_kind("AutoMod: external links") == "automod"
    assert sl.spam_kind("Crypto scam DMs") == "admin"
    assert sl.spam_kind("AutoMod: bad words") is None
    assert sl.spam_kind("Reached 3 warnings") is None
    assert sl.spam_kind("") is None


def test_three_separate_owners_make_a_suspect_and_nothing_is_banned(env):
    ban("-101")
    ban("-102")  # same owner, second group: still one owner
    assert sl.find(SPAMMER) is None
    ban("-201", "spam links")
    assert sl.find(SPAMMER) is None
    ban("-301", "/ban scam")
    entry = sl.find(SPAMMER)
    assert entry.status == "suspected" and entry.owner_count == 3
    assert env.calls == []  # suspected: shown, never acted on


def test_non_spam_bans_and_app_menu_bans_do_not_count(env):
    ban("-101", "Rude to members")
    ban("-201", "Banned by Spammy McSpam")  # Telegram's own menu: the admin's name is not a reason
    ban("-301", "Reached 3 warnings")
    assert SpamSignal.query.count() == 0


def test_opted_out_group_neither_sends_nor_sees(env):
    ban("-101")
    ban("-201", "spam")
    ban("-401", "spam")  # owner D opted out
    assert sl.find(SPAMMER) is None
    ban("-301", "spam")
    ref = group_ref.get("-401", "official")
    assert sl.flagged_in(ref) == [] or not sl.taking_part(ref)
    assert not sl.taking_part(ref)


def test_unban_withdraws_the_owners_signal(env):
    three_owners()
    shared_bans.on_unban("official", "-301", SPAMMER)
    assert sl.find(SPAMMER) is None  # back to two owners, nothing to review


def test_old_signals_expire(env):
    three_owners()
    SpamSignal.query.filter_by(owner_user_id=env.owners[0].id).update(
        {"created_at": datetime.utcnow() - timedelta(days=sl.WINDOW_DAYS + 1)})
    db.session.commit()
    assert sl.evaluate(SPAMMER) is None


def test_a_report_goes_to_review_only(env):
    entry = sl.report(group_ref.get("-101", "official"), SPAMMER, "@spammy", "Sends scam DMs to members")
    assert entry.status == "reported" and env.calls == []


def test_confirm_bans_only_where_auto_ban_is_on_and_the_person_is_known(env):
    three_owners()
    sl.confirm(sl.find(SPAMMER), env.admin.id, "Checked: crypto scam", run=now)
    # -201 (auto-ban) and the custom bot group; not -101 (auto-ban off) nor -401 (opted out).
    assert sorted(env.calls) == [("banChatMember", "-201", SPAMMER), ("banChatMember", "-501", SPAMMER)]
    assert BotEvent.query.filter_by(telegram_group_id="-201", event_type="spam_list_ban").count() == 1
    assert AuditLog.query.filter_by(group_id=env.custom.id, action_type="spam_list_ban").count() == 1


def test_a_vouching_owner_is_never_auto_banned(env):
    three_owners()
    entry = sl.find(SPAMMER)
    sl.vouch(group_ref.get("-201", "official"), SPAMMER, "Known member, false alarm")
    sl.confirm(entry, env.admin.id, "Checked it", run=now)
    assert ("banChatMember", "-201", SPAMMER) not in env.calls


def test_clear_unbans_where_the_list_banned_and_resets_the_count(env):
    three_owners()
    entry = sl.find(SPAMMER)
    sl.confirm(entry, env.admin.id, "Checked it", run=now)
    env.calls.clear()
    sl.clear(entry, env.admin.id, "Appeal accepted", run=now)
    assert sorted(env.calls) == [("unbanChatMember", "-201", SPAMMER), ("unbanChatMember", "-501", SPAMMER)]
    assert entry.applied_chats == []
    ban("-101")  # one fresh signal after the review: not enough to flag again
    assert sl.find(SPAMMER).status == "cleared"


def test_a_first_spam_ban_records_cleanly(env, caplog):
    ban("-101")
    assert sl.find(SPAMMER) is None and SpamSignal.query.count() == 1
    assert "could not record" not in caplog.text


def test_a_cleared_person_stays_cleared_when_new_flags_fade(env):
    three_owners()
    entry = sl.find(SPAMMER)
    sl.clear(entry, env.admin.id, "Appeal accepted", run=now)
    sl.report(group_ref.get("-301", "official"), SPAMMER, "", "Spam again in DMs")
    assert sl.find(SPAMMER).status == "reported"
    sl.vouch(group_ref.get("-301", "official"), SPAMMER, "My mistake")
    assert sl.find(SPAMMER).status == "cleared"
    ban("-101")  # old signals from before the clear must not come back
    assert sl.find(SPAMMER).status == "cleared"


def test_join_flags_suspects_and_bans_confirmed_only_with_auto_ban(env):
    three_owners()
    bot = NS(banned=[])

    async def ban_chat_member(chat_id, user_id):
        bot.banned.append(chat_id)
    bot.ban_chat_member = ban_chat_member
    user = NS(id=SPAMMER, first_name="Spammy")
    run = lambda chat: asyncio.run(sl.enforce_join(env.app, bot, "official", chat, user))  # noqa: E731

    assert run("-201") is False  # suspected: only noted
    assert BotEvent.query.filter_by(telegram_group_id="-201", event_type="spam_list_flag").count() == 1
    sl.confirm(sl.find(SPAMMER), env.admin.id, "Checked it", run=lambda fn, i: None)
    assert run("-101") is False  # auto-ban off
    assert run("-201") is True and bot.banned == ["-201"]
    assert run("-401") is False  # opted out: not even noted
    assert BotEvent.query.filter_by(telegram_group_id="-401").count() == 0


def test_group_burst_limit(env, monkeypatch):
    monkeypatch.setattr(sl, "GROUP_BURST", 2)
    assert [sl._group_burst("-1") for _ in range(3)] == [False, False, True]


def test_kill_switch(env, monkeypatch):
    monkeypatch.setenv("SPAM_LIST_ENABLED", "0")
    three_owners()
    assert SpamSignal.query.count() == 0


def test_group_route_shows_counts_but_not_other_owners_details(env):
    three_owners()
    c = env.app.test_client()
    res = c.get("/api/telegram-groups/-101/spam-list", headers=headers(env.owners[0]))
    assert res.status_code == 200
    body = res.get_json()
    [item] = body["flagged"]
    assert item["owner_count"] == 3 and item["status"] == "suspected" and item["your_mark"] == "automod"
    assert "reason" not in item and "-201" not in str(body)


def test_report_route_needs_a_note(env):
    c = env.app.test_client()
    url = "/api/telegram-groups/-101/spam-list/report"
    assert c.post(url, json={"user_id": "777"}, headers=headers(env.owners[0])).status_code == 400
    res = c.post(url, json={"user_id": "777", "note": "Spam DMs to new members"}, headers=headers(env.owners[0]))
    assert res.status_code == 201 and res.get_json()["status"] == "reported"


def test_admin_routes_need_admin_and_a_note(env):
    three_owners()
    entry_id = sl.find(SPAMMER).id
    c = env.app.test_client()
    assert c.get("/api/admin/spam-list", headers=headers(env.owners[0])).status_code == 403
    res = c.get("/api/admin/spam-list", headers=headers(env.admin))
    assert res.status_code == 200 and res.get_json()["counts"]["suspected"] == 1
    detail = c.get(f"/api/admin/spam-list/{entry_id}", headers=headers(env.admin)).get_json()
    assert len(detail["evidence"]) == 3 and all(e["counts"] for e in detail["evidence"])
    url = f"/api/admin/spam-list/{entry_id}/confirm"
    assert c.post(url, json={}, headers=headers(env.admin)).status_code == 400
    assert c.post(url, json={"note": "Checked: scam"}, headers=headers(env.admin)).status_code == 200
    assert sl.find(SPAMMER).status == "confirmed"


def test_managers_cannot_switch_the_spam_list(env):
    data = {"spam_list": {"enabled": False}, "welcome": {}}
    shared_bans.keep_owner_only(data, 2, 1)
    assert "spam_list" not in data and "welcome" in data
