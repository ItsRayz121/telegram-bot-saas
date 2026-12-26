"""Reports: saved messages, one-time XP; raids: why, false alarm, undo (Guildizer).

Run from discord-board/backend:  python -m pytest tests/test_report_review.py
"""
import os
import sys
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402
from test_campaign_workspace import OWNER, client  # noqa: E402,F401

GID, OTHER = 9760, 9761
CFG = {"rg_enabled": True, "rg_trigger_violators": 3, "rg_duplicate_threshold": 3}


@pytest.fixture(scope="module", autouse=True)
def seed(client):
    from database import SessionLocal
    from models import Guild, GuildSettings, UserGuild
    db = SessionLocal()
    db.add_all([Guild(id=GID, name="R", owner_id=OWNER, plan="free"), Guild(id=OTHER, name="O", owner_id=9749, plan="free")])
    db.flush()
    db.add(UserGuild(user_id=OWNER, guild_id=GID, can_manage=True, is_owner=True))
    db.add(GuildSettings(guild_id=GID, levels_enabled=True))
    db.commit()
    db.close()
    SessionLocal.remove()


@pytest.fixture(autouse=True)
def db(client):
    import raid_guard as rg
    import report_review as rr
    from database import SessionLocal
    from models import Member, ModerationSettings, ModReport, ProtectionEvent, XpEvent
    rr._recent.clear()
    for d in (rg._active, rg._started, rg._why, rg._dupes, rg._violations):
        d.clear()
    s = SessionLocal()
    s.add_all([Member(guild_id=GID, user_id=7, xp=100, level=2), Member(guild_id=GID, user_id=8, xp=120, level=2)])
    s.commit()
    yield s
    s.rollback()
    for m in (Member, ModerationSettings, ModReport, ProtectionEvent, XpEvent):
        s.query(m).filter(m.guild_id.in_([GID, OTHER])).delete(synchronize_session=False)
    s.commit()
    s.close()
    SessionLocal.remove()


def msg(i, text, user=8):
    return NS(id=i, content=text, attachments=[], stickers=[], created_at=datetime(2026, 1, 1, 10, i),
              guild=NS(id=GID), channel=NS(id=55), author=NS(id=user))


def report(db, gid=GID, by=7, **k):
    from models import ModReport
    row = ModReport(guild_id=gid, reporter_id=by, target_id=8, **k)
    db.add(row)
    db.commit()
    return row.id


def xp(db, uid):
    from models import Member
    db.expire_all()
    return db.get(Member, {"guild_id": GID, "user_id": uid}).xp


def test_only_last_messages_and_only_where_reports_are_on(monkeypatch):
    import report_review as rr
    for i in range(1, 7):
        rr.remember({}, msg(i, f"m{i}"))
    rr.remember({"reports": {"enabled": False}}, msg(9, "secret"))
    snap = rr.snapshot(GID, 8, msg(5, "m5"))
    assert [m["text"] for m in snap["messages"]] == ["m3", "m4", "m5", "m6"]
    assert snap["messages"][2]["reported"] is True and snap["link"] == f"https://discord.com/channels/{GID}/55/5"
    assert rr.snapshot(GID, 99, msg(3, "old", 99))["messages"][0]["text"] == "old"
    assert rr.snapshot(GID, 1234) is None
    monkeypatch.setenv("REPORT_MESSAGES", "0")
    assert rr.snapshot(GID, 8) is None


def test_good_report_moves_xp_once(client, db):
    rid = report(db, message_id=5, details={"messages": [{"id": "5", "text": "buy"}], "link": None})
    twin = report(db, by=9, message_id=5)
    base = f"/api/guilds/{GID}/reports"
    got = client.get(f"{base}?status=all&limit=1").get_json()
    assert (got["total"], got["open"], len(got["reports"])) == (2, 2, 1) and "details" not in got["reports"][0]
    one = client.get(f"{base}/{rid}").get_json()
    assert one["report"]["details"]["messages"][0]["text"] == "buy" and one["report"]["times_reported"] == 2
    assert (one["reward_xp"], one["penalty_xp"], one["xp_on"]) == (20, 50, True)
    done = client.post(f"{base}/{rid}/review", json={"status": "actioned"}).get_json()["report"]
    assert (done["reward_xp"], done["penalty_xp"]) == (20, 50) and (xp(db, 7), xp(db, 8)) == (120, 70)
    assert client.post(f"{base}/{rid}/review", json={"status": "actioned"}).status_code == 409
    client.post(f"{base}/{twin}/review", json={"status": "actioned"})
    assert (xp(db, 7), xp(db, 8), xp(db, 9)) == (120, 70, 20)


def test_false_report_changes_no_xp_and_other_servers_are_closed(client, db):
    rid, foreign = report(db), report(db, gid=OTHER)
    assert client.post(f"/api/guilds/{GID}/reports/{rid}/review", json={"status": "dismissed"}).status_code == 200
    assert (xp(db, 7), xp(db, 8)) == (100, 120)
    assert client.get(f"/api/guilds/{GID}/reports/{foreign}").status_code == 404
    assert client.post(f"/api/guilds/{GID}/reports/{foreign}/review", json={"status": "actioned"}).status_code == 409
    assert client.get(f"/api/guilds/{OTHER}/reports/{foreign}").status_code in (403, 404)


def test_amounts_are_saved_and_clamped(client, db):
    client.put(f"/api/guilds/{GID}/moderation", json={"reports": {"reward_xp": 0, "penalty_xp": 99999}})
    rid = report(db)
    row = client.post(f"/api/guilds/{GID}/reports/{rid}/review", json={"status": "actioned"}).get_json()["report"]
    assert (row["reward_xp"], row["penalty_xp"]) == (0, 120) and xp(db, 8) == 0


def test_saved_text_is_deleted_after_30_days(db):
    import report_review as rr
    from models import ModReport
    old = report(db, details={"messages": []}, created_at=datetime.utcnow() - timedelta(days=31))
    new = report(db, details={"messages": []})
    assert rr.forget_old(db) == 1
    db.commit()
    db.expire_all()
    assert db.get(ModReport, old).details is None and db.get(ModReport, new).details == {"messages": []}


def _raid(cfg, n, start=0):
    import raid_guard as rg
    return [rg.note_message(GID, start + i, "Free crypto here", cfg, name=f"u{i}") for i in range(n)]


def test_alarm_explains_itself():
    import raid_guard as rg
    assert _raid(CFG, 3) == [False, False, True]
    info = rg.why(GID)
    assert (info["kind"], info["count"], info["needed"], info["sample"]) == ("same_text", 3, 3, "Free crypto here")
    assert rg.explain(info) == "3 accounts posted the same message within 60 seconds"
    rg.deactivate(GID)
    for i in range(3):
        rg.note_violation(GID, i, CFG, name="n", rule="link", text="x")
    assert (rg.why(GID)["kind"], rg.why(GID)["rules"]) == ("violations", ["link"])


def test_false_alarm_lifts_and_learns_with_undo(client, db):
    import protection
    import raid_guard as rg
    from models import ProtectionEvent
    _raid(CFG, 3)
    protection.log_event(db, GID, "raid", "restricted", meta={"raid": rg.why(GID)})
    db.commit()
    eid = db.query(ProtectionEvent).filter_by(guild_id=GID).one().id
    url = f"/api/guilds/{GID}/raid-events/{eid}/review"
    out = client.post(url, json={"verdict": "false"}).get_json()
    assert out["extra"] == 1 and out["metadata"]["raid"]["count"] == 3
    assert client.post(url, json={"verdict": "false"}).get_json()["extra"] == 1
    db.expire_all()
    cfg = {**protection.load_snapshot(db, GID), **CFG}
    assert rg.is_active(GID) and not rg.is_locked_down(GID, None, cfg)
    assert _raid(cfg, 4, 50) == [False, False, False, True]
    # Saving the moderation page can't overwrite what was learned.
    client.put(f"/api/guilds/{GID}/moderation", json={"raid_learning": {"extra": 0}})
    assert client.get(f"/api/guilds/{GID}/moderation").get_json()["raid_learning"]["extra"] == 1
    assert client.post(url, json={"verdict": None}).get_json()["extra"] == 0
    assert client.post(url, json={"verdict": "real"}).get_json()["extra"] == 0
    assert client.get(f"/api/guilds/{GID}/protection/events").get_json()["events"][0]["metadata"]["verdict"] == "real"
