"""Shared ban list (shared_bans.py) on the official bot and custom bots.

Run from the repo root:  python -m pytest backend/tests/test_shared_bans.py
"""
import asyncio
import os
from datetime import datetime, timezone
from types import SimpleNamespace as NS

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-with-enough-length-1234")
os.environ.setdefault("ENCRYPTION_KEY", "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmE=")
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token

from backend import group_ref, shared_bans as sb
from backend.models import (db, AuditLog, Bot, BotEvent, Group, SharedBan, TelegramGroup,
                            TelegramGroupAccess, User)
import backend.assistant.hub_models  # noqa: F401
from backend.routes.shared_bans import shared_bans_bp

ON = {"shared_bans": {"enabled": True}}
OFFICIAL_A, OFFICIAL_B, OFFICIAL_OFF, CUSTOM, FOREIGN = "-1001", "-1002", "-1003", "-1004", "-1005"


def now(fn, row_id):
    """Run the background part in place."""
    fn(row_id)


@pytest.fixture()
def env(monkeypatch):
    monkeypatch.delenv("SHARED_BANS_ENABLED", raising=False)
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", JWT_SECRET_KEY=os.environ["JWT_SECRET_KEY"],
                      JWT_TOKEN_LOCATION=["headers"], TESTING=True, SECRET_KEY="x")
    db.init_app(app)
    JWTManager(app)
    app.register_blueprint(shared_bans_bp)
    calls = []

    def fake_call(token, method, **p):
        calls.append((method, p["chat_id"], p["user_id"]))
        return (False, "Forbidden") if p["chat_id"] in fake_call.refuse else (True, True)
    fake_call.refuse = set()
    monkeypatch.setattr(group_ref, "telegram_call", fake_call)
    monkeypatch.setattr(sb, "PAUSE_SECONDS", 0)
    monkeypatch.setattr(sb, "_background", now)
    with app.app_context():
        db.create_all()
        owner, other, manager = (User(email=f"{n}@x.io", full_name=n, auth_provider="email") for n in "abc")
        db.session.add_all([owner, other, manager])
        db.session.flush()
        for chat, uid, st in ((OFFICIAL_A, owner.id, ON), (OFFICIAL_B, owner.id, ON),
                              (OFFICIAL_OFF, owner.id, {}), (FOREIGN, other.id, ON)):
            db.session.add(TelegramGroup(telegram_group_id=chat, title=f"G{chat}", owner_user_id=uid,
                                         bot_status="active", settings=dict(st)))
        bot = Bot(user_id=owner.id, bot_username="my_bot", bot_token="x", is_active=True)
        bot.set_token("1:abc")
        db.session.add(bot)
        db.session.flush()
        group = Group(bot_id=bot.id, telegram_group_id=CUSTOM, group_name="Custom", settings=dict(ON))
        db.session.add(group)
        db.session.add(TelegramGroupAccess(telegram_group_id=OFFICIAL_A, user_id=manager.id,
                                           role="manager", invited_by=owner.id))
        db.session.commit()
        yield NS(app=app, calls=calls, fake=fake_call, owner=owner, manager=manager, other=other,
                 bot_key=f"bot:{bot.id}", bot=bot, group=group)


def test_ban_reaches_only_the_owners_opted_in_groups(env):
    row = sb.on_ban("official", OFFICIAL_A, 77, "@spam", "Scam links", run=now)
    assert sorted(env.calls) == [("banChatMember", OFFICIAL_B, 77), ("banChatMember", CUSTOM, 77)]
    assert sorted(row.applied_chats) == sorted([OFFICIAL_B, CUSTOM])
    assert BotEvent.query.filter_by(telegram_group_id=OFFICIAL_B, event_type="shared_ban").count() == 1
    assert AuditLog.query.filter_by(group_id=env.group.id, action_type="shared_ban").count() == 1


def test_ban_in_a_custom_bot_group_reaches_official_groups(env):
    sb.on_ban(env.bot_key, CUSTOM, 78, run=now)
    assert {c[1] for c in env.calls} == {OFFICIAL_A, OFFICIAL_B}


def test_group_that_did_not_opt_in_shares_nothing(env):
    assert sb.on_ban("official", OFFICIAL_OFF, 79, run=now) is None
    assert env.calls == [] and SharedBan.query.count() == 0


def test_second_ban_does_not_fan_out_again(env):
    sb.on_ban("official", OFFICIAL_A, 80, run=now)
    n = len(env.calls)
    sb.on_ban("official", OFFICIAL_B, 80, run=now)
    assert len(env.calls) == n and SharedBan.query.count() == 1


def test_unban_lifts_everywhere_and_a_new_ban_starts_over(env):
    sb.on_ban("official", OFFICIAL_A, 81, run=now)
    env.calls.clear()
    sb.on_unban("official", OFFICIAL_B, 81, run=now)
    assert {c[1] for c in env.calls} == {OFFICIAL_A, OFFICIAL_B, CUSTOM}
    assert {c[0] for c in env.calls} == {"unbanChatMember"}
    assert sb.find(env.owner.id, 81) is None
    env.calls.clear()
    sb.on_ban("official", OFFICIAL_B, 81, run=now)
    assert {c[1] for c in env.calls} == {OFFICIAL_A, CUSTOM}


def test_lift_never_unbans_where_the_list_did_not_ban(env):
    env.fake.refuse = {OFFICIAL_B}
    sb.on_ban("official", OFFICIAL_A, 82, run=now)
    env.calls.clear()
    sb.on_unban("official", OFFICIAL_A, 82, run=now)
    assert OFFICIAL_B not in {c[1] for c in env.calls}


def test_mass_ban_stops_reaching_other_groups(env, monkeypatch):
    monkeypatch.setattr(sb, "BURST_LIMIT", 3)
    sb._paused.clear()
    for uid in range(200, 206):
        sb.on_ban("official", OFFICIAL_A, uid, run=now)
    assert SharedBan.query.count() == 3 and len(env.calls) == 6
    assert BotEvent.query.filter_by(event_type="shared_ban_paused").count() == 1


class FakeBot:
    def __init__(self):
        self.banned = []

    async def ban_chat_member(self, chat_id, user_id):
        self.banned.append((str(chat_id), user_id))


@pytest.mark.parametrize("which", ["official", "custom"])
def test_listed_person_is_banned_on_join(env, which):
    sb.add(env.owner.id, 83, "@bad", "Known scammer", run=lambda *a: None)
    key, chat = ("official", OFFICIAL_A) if which == "official" else (env.bot_key, CUSTOM)
    bot = FakeBot()
    joiner = NS(id=83, first_name="Bad")
    assert asyncio.run(sb.enforce_join(env.app, bot, key, chat, joiner)) is True
    assert bot.banned == [(chat, 83)]
    assert asyncio.run(sb.enforce_join(env.app, bot, key, chat, NS(id=84, first_name="Ok"))) is False


def test_join_not_checked_when_off_foreign_or_killed(env, monkeypatch):
    sb.add(env.owner.id, 85, run=lambda *a: None)
    bot, joiner = FakeBot(), NS(id=85, first_name="X")
    assert not asyncio.run(sb.enforce_join(env.app, bot, "official", OFFICIAL_OFF, joiner))
    assert not asyncio.run(sb.enforce_join(env.app, bot, "official", FOREIGN, joiner))
    monkeypatch.setenv("SHARED_BANS_ENABLED", "0")
    assert not asyncio.run(sb.enforce_join(env.app, bot, "official", OFFICIAL_A, joiner))
    assert sb.on_ban("official", OFFICIAL_A, 86, run=now) is None
    assert bot.banned == [] and env.calls == []


def _change(old, new, actor_id=5, actor_bot=False, until=None, user_id=90):
    return NS(chat=NS(id=int(OFFICIAL_A)), from_user=NS(id=actor_id, is_bot=actor_bot, first_name="Mod"),
              old_chat_member=NS(status=old),
              new_chat_member=NS(status=new, until_date=until, user=NS(id=user_id, username="u", first_name="U")))


def test_bans_made_in_the_telegram_app_are_shared(env):
    run = lambda c: asyncio.run(sb.on_member_update(env.app, "official", c))
    run(_change("member", "kicked", actor_bot=True))                                    # any bot: skip
    run(_change("member", "kicked", until=datetime(2030, 1, 1, tzinfo=timezone.utc)))   # temporary: skip
    run(_change("member", "left", actor_id=90))                                         # left on their own
    assert SharedBan.query.count() == 0
    run(_change("member", "kicked", until=datetime(1970, 1, 1, tzinfo=timezone.utc)))   # 0 = forever
    db.session.expire_all()
    assert sb.find(env.owner.id, 90) is not None
    run(_change("kicked", "left"))
    db.session.expire_all()
    assert sb.find(env.owner.id, 90) is None


def test_shared_manager_cannot_switch_it():
    assert sb.keep_owner_only({"shared_bans": {"enabled": True}, "welcome": {}}, 2, 1) == {"welcome": {}}
    assert "shared_bans" in sb.keep_owner_only({"shared_bans": {}}, 1, 1)


def _h(user):
    return {"Authorization": f"Bearer {create_access_token(identity=str(user.id))}"}


def test_dashboard_list_add_remove(env):
    c = env.app.test_client()
    for base in (f"/api/telegram-groups/{OFFICIAL_A}", f"/api/bots/{env.bot.id}/groups/{env.group.id}"):
        assert c.post(f"{base}/shared-bans", json={"user_id": "@name"}, headers=_h(env.owner)).status_code == 400
        r = c.post(f"{base}/shared-bans", json={"user_id": "555", "reason": "r"}, headers=_h(env.owner))
        assert r.status_code == 201, r.json
        body = c.get(f"{base}/shared-bans", headers=_h(env.owner)).json
        assert body["total"] == 1 and body["group_count"] == 3 and body["bans"][0]["applied_count"] == 3
        assert c.delete(f"{base}/shared-bans/{body['bans'][0]['id']}", headers=_h(env.owner)).status_code == 200
        assert c.get(f"{base}/shared-bans", headers=_h(env.owner)).json["total"] == 0


def test_dashboard_hides_the_list_from_everyone_but_the_owner(env):
    c = env.app.test_client()
    row, _ = sb.add(env.owner.id, 99, run=lambda *a: None)
    url = f"/api/telegram-groups/{OFFICIAL_A}/shared-bans"
    body = c.get(url, headers=_h(env.manager)).json
    assert body["bans"] == [] and body["is_owner"] is False and "groups" not in body
    assert c.post(url, json={"user_id": "1"}, headers=_h(env.manager)).status_code == 403
    assert c.delete(f"{url}/{row.id}", headers=_h(env.manager)).status_code == 403
    assert c.get(url, headers=_h(env.other)).status_code == 404
    foreign = f"/api/telegram-groups/{FOREIGN}/shared-bans/{row.id}"
    assert c.delete(foreign, headers=_h(env.other)).status_code == 404


def test_custom_bots_ask_telegram_for_member_updates():
    from backend.bot_manager import ALLOWED_UPDATES
    assert {"chat_member", "message_reaction", "chat_join_request", "edited_message"} <= set(ALLOWED_UPDATES)
