"""Retry cap (retry_policy.py): scheduled jobs try 4 times, 1/5/15 min apart, then stop.
Covers the ended-campaign post update and the tempban expiry unban.

Run from discord-board/backend:  python -m pytest tests/test_retry_caps.py
"""
import os
import sys
import tempfile
from datetime import datetime, timedelta

_DB = os.path.join(tempfile.mkdtemp(), "retry.db")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_DB}")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

G = 9761


@pytest.fixture(autouse=True)
def world(monkeypatch):
    monkeypatch.delenv("RETRY_CAPS", raising=False)
    from database import SessionLocal, init_db
    from models import Campaign, Guild, ScheduledModAction
    init_db()
    db = SessionLocal()
    if db.get(Guild, G) is None:
        db.add(Guild(id=G, name="G", owner_id=1, plan="pro"))
    db.commit()
    db.close()
    yield
    db = SessionLocal()
    db.query(Campaign).filter(Campaign.guild_id == G).delete(synchronize_session=False)
    db.query(ScheduledModAction).filter(ScheduledModAction.guild_id == G).delete(synchronize_session=False)
    db.commit()
    db.close()
    SessionLocal.remove()


def _expired_campaign():
    from database import SessionLocal
    from models import Campaign
    db = SessionLocal()
    c = Campaign(guild_id=G, type="proof_collection", title="T", status="active", channel_id=5, message_id=7,
                 post_status="posted", posted_at=datetime.utcnow(),
                 ends_at=datetime.utcnow() - timedelta(hours=1), settings={})
    db.add(c)
    db.commit()
    cid = c.id
    db.close()
    SessionLocal.remove()
    return cid


def _to_close():
    import campaign_runtime as cr
    return [c for c, g in cr.campaigns_to_close() if g == G]


def _age_last_try(cid, seconds):
    from database import SessionLocal
    from models import Campaign
    from sqlalchemy.orm.attributes import flag_modified
    db = SessionLocal()
    c = db.get(Campaign, cid)
    s = dict(c.settings)
    s["_close_last"] = (datetime.utcnow() - timedelta(seconds=seconds)).isoformat()
    c.settings = s
    flag_modified(c, "settings")
    db.commit()
    db.close()
    SessionLocal.remove()


def test_ended_post_update_backs_off_then_stops():
    import campaign_runtime as cr
    cid = _expired_campaign()
    assert _to_close() == [cid]
    gave = [cr.close_post_failed(cid)]
    assert _to_close() == []              # waiting 1 minute
    _age_last_try(cid, 61)
    assert _to_close() == [cid]
    gave.append(cr.close_post_failed(cid))
    _age_last_try(cid, 301)
    gave.append(cr.close_post_failed(cid))
    _age_last_try(cid, 901)
    assert _to_close() == [cid]
    gave.append(cr.close_post_failed(cid))
    assert gave == [False, False, False, True]   # gave up exactly once, on try 4
    _age_last_try(cid, 99999)
    assert _to_close() == []              # never again


def test_kill_switch_keeps_retrying(monkeypatch):
    import campaign_runtime as cr
    monkeypatch.setenv("RETRY_CAPS", "off")
    cid = _expired_campaign()
    for _ in range(6):
        assert cr.close_post_failed(cid) is False
    assert _to_close() == [cid]


def test_tempban_unban_is_retried_then_given_up():
    from database import SessionLocal
    from models import ScheduledModAction
    import moderation_runtime as mr
    db = SessionLocal()
    a = ScheduledModAction(guild_id=G, user_id=42, action="unban", due_at=datetime.utcnow())
    db.add(a)
    db.commit()
    aid = a.id
    results = []
    for _ in range(4):
        results.append(mr.retry_later(db, aid))
        db.commit()
        row = db.get(ScheduledModAction, aid)
        if not row.done:
            assert row.due_at > datetime.utcnow()   # pushed back, not retried every tick
    assert results == [False, False, False, True]
    assert db.get(ScheduledModAction, aid).done
    db.close()
    SessionLocal.remove()


def _settings_and_status(cid):
    from database import SessionLocal
    from models import Campaign
    db = SessionLocal()
    c = db.get(Campaign, cid)
    out = (dict(c.settings or {}), c.status)
    db.close()
    SessionLocal.remove()
    return out


def test_giving_up_still_closes_an_expired_campaign():
    import campaign_runtime as cr
    cid = _expired_campaign()
    for _ in range(4):
        cr.close_post_failed(cid)
    settings, status = _settings_and_status(cid)
    assert status == "closed" and settings["_post_closed"]


def test_successful_close_resets_the_count_for_next_time():
    import campaign_runtime as cr
    cid = _expired_campaign()
    cr.close_post_failed(cid)
    cr.mark_closed(cid, flag_post=True)
    settings, _ = _settings_and_status(cid)
    assert "_close_tries" not in settings and "_close_last" not in settings
