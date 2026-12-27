"""work_pulse: one shared yes/no query that must never hide work. Plus on-demand clean-up timers."""
import asyncio
import os
import sys
import tempfile
from datetime import datetime, timedelta

os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "pulse.db"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

OWNER, G = 92001, 92002


@pytest.fixture
def db():
    from database import SessionLocal, init_db
    from models import Campaign, CampaignSubmission, CommandCleanupJob, Guild, GuildBackup, User
    init_db()
    s = SessionLocal()
    for m in (CampaignSubmission, Campaign, GuildBackup, CommandCleanupJob):
        s.query(m).delete()
    if s.get(User, OWNER) is None:
        s.add(User(id=OWNER, username="o"))
        s.flush()
        s.add(Guild(id=G, name="Pulse", owner_id=OWNER, plan="free"))
    s.commit()
    yield s
    s.rollback()
    for m in (CampaignSubmission, Campaign, GuildBackup, CommandCleanupJob):
        s.query(m).delete()
    s.commit()
    s.close()
    SessionLocal.remove()


def campaign(**kw):
    from models import Campaign
    base = dict(guild_id=G, title="t", type="custom", status="active", needs_post=False, needs_unpost=False)
    return Campaign(**{**base, **kw})


def on():
    import work_pulse
    work_pulse.reset()
    return {q for q, v in work_pulse.pending().items() if v}


def test_nothing_to_do(db):
    db.add(campaign(post_status="posted", message_id=5, ends_at=datetime.utcnow() + timedelta(days=1)))
    db.commit()
    assert on() == set()


@pytest.mark.parametrize("fields,queue", [
    (dict(needs_post=True), "post"),
    (dict(needs_unpost=True, status="closed"), "unpost"),
    (dict(post_status="posted", message_id=5, ends_at=datetime.utcnow() - timedelta(minutes=1)), "close"),
    (dict(post_status="posted", message_id=5, status="closed", posted_at=datetime.utcnow()), "close"),
])
def test_campaign_work_is_seen_and_matches_the_real_queue(db, fields, queue):
    import campaign_runtime as rt
    db.add(campaign(**fields))
    db.commit()
    assert on() == {queue}
    real = {"post": rt.campaigns_to_post, "unpost": rt.campaigns_to_unpost, "close": rt.campaigns_to_close}
    assert real[queue]()


def test_notice_and_backup_work_is_seen(db):
    from models import CampaignSubmission, GuildBackup
    c = campaign()
    db.add(c)
    db.flush()
    db.add(CampaignSubmission(campaign_id=c.id, user_id=1, notify_status="pending"))
    db.add(GuildBackup(guild_id=G, needs_snapshot=True))
    db.commit()
    assert on() == {"notices", "backups"}


def test_answer_is_shared_then_refreshed(db, monkeypatch):
    import work_pulse
    clock, reads = [100.0], []
    monkeypatch.setattr(work_pulse.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(work_pulse, "_read", lambda: reads.append(1) or dict.fromkeys(work_pulse.QUEUES, False))
    work_pulse.pending(), work_pulse.pending()
    assert len(reads) == 1
    clock[0] += 10
    work_pulse.pending()
    assert len(reads) == 2


def test_error_or_kill_switch_reads_every_queue(db, monkeypatch):
    import work_pulse

    def boom():
        raise RuntimeError("db down")
    monkeypatch.setattr(work_pulse, "_read", boom)
    assert all(work_pulse.pending().values())
    monkeypatch.setenv("WORK_PULSE_SECONDS", "0")
    assert all(work_pulse.pending().values())


def test_unchanged_settings_are_not_read_again(db, monkeypatch):
    import settings_scan
    clock, scans, fp = [100.0], [], ["a"]
    monkeypatch.setattr(settings_scan.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(settings_scan, "_fingerprint", lambda m: fp[0])
    monkeypatch.setattr(settings_scan, "_scan", lambda m: scans.append(m) or [(G, {"n": len(scans)})])
    assert settings_scan.guild_extras() == [(G, {"n": 1})]
    clock[0] += 11
    assert settings_scan.guild_extras() == [(G, {"n": 1})] and len(scans) == 1
    fp[0] = "b"                                   # the dashboard changed something
    clock[0] += 11
    assert settings_scan.guild_extras() == [(G, {"n": 2})]
    fp[0] = None                                  # unknown: always read
    clock[0] += 11
    settings_scan.guild_extras()
    clock[0] += 11
    settings_scan.guild_extras()
    assert len(scans) == 4


def test_cleanup_timers_for_retry_and_restart(db, monkeypatch):
    import command_cleanup as cc
    planned = []

    async def fake_run_at(job_id, at):
        planned.append((job_id, (at - datetime.utcnow()).total_seconds()))
    monkeypatch.setattr(cc, "run_at", fake_run_at)
    late = cc.create_job("1", G, "rank", "1", "tok", datetime.utcnow() - timedelta(seconds=1))
    soon = cc.create_job("1", G, "rank", "1", "tok", datetime.utcnow() + timedelta(seconds=300))

    async def retry(_app, _token):
        return "retry"

    async def go():
        await cc.execute(late, retry)
        assert await cc.adopt_waiting("2") == 0
        await cc.adopt_waiting("1")
        await asyncio.sleep(0)
    asyncio.run(go())
    assert planned[0][0] == late and 25 < planned[0][1] < 35
    assert any(j == soon and 280 < s <= 300 for j, s in planned)
