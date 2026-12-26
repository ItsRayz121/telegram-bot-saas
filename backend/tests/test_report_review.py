"""Reports: saved messages, one-time XP; raids: why, false alarm, undo.

Run from the repo root:  python -m pytest backend/tests/test_report_review.py
"""
import os
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

from cryptography.fernet import Fernet

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "x" * 40)
os.environ.setdefault("ENCRYPTION_KEY", Fernet.generate_key().decode())
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token

import backend.assistant.hub_models  # noqa: F401
from backend import raid_review, report_review as rr
from backend.bot_features import raid_guard as rg
from backend.models import (db, AuditLog, Bot, BotEvent, Group, Member, OfficialMember, OfficialReportedMessage,
                            ReportedMessage, TelegramGroup, User, XpEvent)

CHAT = "-1001"
RAID = {"raid_guard": {"enabled": True, "trigger_violators": 3, "duplicate_threshold": 3}}


@pytest.fixture()
def app():
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", TESTING=True, SECRET_KEY="x",
                      JWT_SECRET_KEY="x" * 40,
                      SQLALCHEMY_ENGINE_OPTIONS={"connect_args": {"check_same_thread": False}})
    db.init_app(app)
    JWTManager(app)
    from backend.routes.reports import reports_bp
    app.register_blueprint(reports_bp, url_prefix="/api")
    rr._recent.clear()
    for d in (rg._active, rg._started, rg._why, rg._dupes, rg._violations):
        d.clear()
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()


@pytest.fixture(params=["official", "custom"])
def world(app, request):
    """(ref getter, url base, auth headers, add report, xp of)"""
    from backend import group_ref
    u = User(email="o@x.co", full_name="O", auth_provider="email", subscription_tier="pro")
    other = User(email="p@x.co", full_name="P", auth_provider="email", subscription_tier="pro")
    db.session.add_all([u, other])
    db.session.flush()
    if request.param == "official":
        g = TelegramGroup(telegram_group_id=CHAT, title="G", owner_user_id=u.id, bot_status="active", settings=dict(RAID))
        db.session.add(g)
        key, base = "official", f"/api/telegram-groups/{CHAT}"
        member = lambda i, xp: OfficialMember(telegram_group_id=CHAT, telegram_user_id=str(i), xp=xp, level=1)
        report = lambda **k: OfficialReportedMessage(telegram_group_id=CHAT, reporter_user_id=str(k.pop("by", 7)),
                                                     reported_user_id="8", **k)
        find = lambda i: OfficialMember.query.filter_by(telegram_user_id=str(i)).first()
    else:
        b = Bot(user_id=u.id, bot_username="b", bot_name="b", bot_token="t")
        db.session.add(b)
        db.session.flush()
        g = Group(bot_id=b.id, telegram_group_id=CHAT, group_name="G", settings=dict(RAID))
        db.session.add(g)
        db.session.flush()
        key, base = f"bot:{b.id}", f"/api/bots/{b.id}/groups/{g.id}"
        gid = g.id
        member = lambda i, xp: Member(group_id=gid, telegram_user_id=str(i), xp=xp, level=1)
        report = lambda **k: ReportedMessage(group_id=gid, reporter_user_id=k.pop("by", 7), reported_user_id=8, **k)
        find = lambda i: Member.query.filter_by(telegram_user_id=str(i)).first()
    db.session.add_all([member(7, 100), member(8, 120)])
    db.session.commit()
    head = lambda user: {"Authorization": "Bearer " + create_access_token(identity=str(user.id))}
    return NS(ref=lambda: group_ref.get(CHAT, key), base=base, me=head(u), stranger=head(other), report=report,
              xp=lambda i: (db.session.expire_all(), find(i).xp)[1], key=key)


def msg(i, text, user=8, username=None, chat=int(CHAT)):
    return NS(message_id=i, text=text, caption=None, chat_id=chat, date=datetime(2026, 1, 1, 10, i),
              from_user=NS(id=user, is_bot=False, username=username, first_name="N"))


def save(row):
    db.session.add(row)
    db.session.commit()
    return row.id


def test_only_last_messages_are_kept_and_only_where_reports_are_on(app):
    chat = NS(id=int(CHAT), username=None)
    for i in range(1, 7):
        rr.remember({"reports": {"enabled": True}}, msg(i, f"m{i}"))
    rr.remember({"reports": {"enabled": True}}, msg(9, "/report"))
    rr.remember({"reports": {"enabled": False}}, msg(10, "secret"))
    snap = rr.snapshot(chat, 8, msg(5, "m5"))
    assert [m["text"] for m in snap["messages"]] == ["m3", "m4", "m5", "m6"]
    assert [m.get("reported") for m in snap["messages"]] == [None, None, True, None]
    assert snap["link"].endswith("/5")
    # A message from before the restart is still shown: Telegram sends it with the reply.
    assert rr.snapshot(chat, 99, msg(3, "old", 99))["messages"][0]["reported"] is True


def test_kill_switch_saves_no_text(app, monkeypatch):
    monkeypatch.setenv("REPORT_MESSAGES", "0")
    rr.remember({}, msg(1, "x"))
    assert not rr._recent and rr.snapshot(NS(id=1, username=None), 8, msg(1, "x")) is None


def test_good_report_moves_xp_once(app, world):
    c = app.test_client()
    rid = save(world.report(reason="spam", reported_message_id=5, details={"messages": [{"id": 5, "text": "buy"}], "link": None}))
    twin = save(world.report(by=9, reported_message_id=5))
    got = c.get(f"{world.base}/reports?limit=1", headers=world.me).get_json()
    assert got["total"] == 2 and got["open"] == 2 and len(got["reports"]) == 1 and "details" not in got["reports"][0]
    one = c.get(f"{world.base}/reports/{rid}", headers=world.me).get_json()
    assert one["report"]["details"]["messages"][0]["text"] == "buy" and one["report"]["times_reported"] == 2
    res = c.post(f"{world.base}/reports/{rid}/review", json={"outcome": "good"}, headers=world.me)
    assert res.status_code == 200, res.get_json()
    assert (res.get_json()["report"]["reward_xp"], res.get_json()["report"]["penalty_xp"]) == (20, 50)
    assert (world.xp(7), world.xp(8)) == (120, 70)
    assert c.post(f"{world.base}/reports/{rid}/review", json={"outcome": "good"}, headers=world.me).status_code == 409
    # The same message reported by someone else: they are rewarded, the member isn't charged again.
    c.post(f"{world.base}/reports/{twin}/review", json={"outcome": "good"}, headers=world.me)
    assert (world.xp(7), world.xp(8), world.xp(9)) == (120, 70, 20)
    assert sorted(e.amount for e in XpEvent.query.all()) == [-50, 20, 20]


def test_false_report_and_strangers_change_nothing(app, world):
    c = app.test_client()
    rid = save(world.report())
    assert c.post(f"{world.base}/reports/{rid}/review", json={"outcome": "good"}, headers=world.stranger).status_code == 404
    assert c.post(f"{world.base}/reports/{rid}/review", json={"outcome": "x"}, headers=world.me).status_code == 400
    assert c.post(f"{world.base}/reports/{rid}/review", json={"outcome": "false"}, headers=world.me).status_code == 200
    assert (world.xp(7), world.xp(8)) == (100, 120)


def test_amounts_and_floor(app, world):
    ref = world.ref()
    ref.save_section("reports", {"reward_xp": 0, "penalty_xp": 500})
    rid = save(world.report())
    row = rr.decide(world.ref(), rid, "good", 1)
    assert (row.reward_xp, row.penalty_xp) == (0, 120) and (world.xp(7), world.xp(8)) == (100, 0)


def test_saved_text_is_deleted_after_30_days(app, world):
    old = save(world.report(details={"messages": []}, created_at=datetime.utcnow() - timedelta(days=31)))
    new = save(world.report(details={"messages": []}))
    assert rr.forget_old() == 1 and rr.forget_old() == 0
    model, q = rr.query(world.ref())
    assert db.session.get(model, old).details is None and db.session.get(model, new).details == {"messages": []}


# ── Raids ────────────────────────────────────────────────────────────────────

def _raid(settings, n, start=0):
    return [rg.note_message(CHAT, start + i, "Free crypto here", settings, name=f"@u{i}") for i in range(n)]


def test_alarm_explains_itself(app):
    assert _raid(RAID, 3) == [False, False, True]
    info = rg.why(CHAT)
    assert (info["kind"], info["count"], info["needed"], info["sample"]) == ("same_text", 3, 3, "Free crypto here")
    assert [a["name"] for a in info["accounts"]] == ["@u0", "@u1", "@u2"]
    assert rg.explain(info) == "3 accounts posted the same message within 60 seconds"
    rg.deactivate(CHAT)
    for i in range(3):
        rg.note_violation(CHAT, i, RAID, rule="Bad word", text="x")
    assert rg.why(CHAT)["kind"] == "violations" and rg.why(CHAT)["rules"] == ["Bad word"]


def test_false_alarm_lifts_and_learns_with_undo(app, world):
    _raid(world.ref().settings, 3)
    assert rg.is_active(CHAT)
    eid = save(BotEvent(telegram_group_id=CHAT, event_type="raid_mode_activated", metadata_={"raid": rg.why(CHAT)})
               if world.key == "official" else
               AuditLog(group_id=world.ref().row.id, action_type="raid_mode_activated", extra_data={"raid": rg.why(CHAT)}))
    rg._started[CHAT] -= timedelta(seconds=2)
    c = app.test_client()
    url = f"{world.base}/raid-events/{eid}/review"
    assert c.post(url, json={"verdict": "false"}, headers=world.stranger).status_code == 404
    out = c.post(url, json={"verdict": "false"}, headers=world.me).get_json()
    assert out["extra"] == 1 and out["metadata"]["raid"]["count"] == 3
    assert c.post(url, json={"verdict": "false"}, headers=world.me).get_json()["extra"] == 1  # pressing twice
    s = world.ref().settings
    assert not rg.is_locked_down(CHAT, s) and s["raid_guard"]["trigger_violators"] == 3
    assert _raid(s, 4, 50) == [False, False, False, True]      # one more account than before
    assert c.post(url, json={"verdict": None}, headers=world.me).get_json()["extra"] == 0
    assert c.post(url, json={"verdict": "real"}, headers=world.me).get_json()["extra"] == 0


def test_learning_is_capped(app, world):
    ref = world.ref()
    ref.save_section(rg.LEARN_KEY, {"extra": 5})
    eid = save(BotEvent(telegram_group_id=CHAT, event_type="raid_mode_activated")
               if world.key == "official" else AuditLog(group_id=ref.row.id, action_type="raid_mode_activated"))
    assert raid_review.review(world.ref(), eid, "false")["extra"] == 5
    assert raid_review.review(world.ref(), eid, None)["extra"] == 5   # nothing was added, so nothing to take back


def test_page_save_cannot_overwrite_what_was_learned():
    from backend.routes.settings import clean_settings_payload
    assert "raid_learning" not in clean_settings_payload({"raid_learning": {"extra": 0}}, {})[0]
