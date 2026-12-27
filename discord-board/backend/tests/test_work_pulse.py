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
    monkeypatch.setattr(work_pulse, "_read", lambda g="fast": reads.append(1) or dict.fromkeys(work_pulse.QUEUES["fast"], False))
    work_pulse.pending(), work_pulse.pending()
    assert len(reads) == 1
    clock[0] += 10
    work_pulse.pending()
    assert len(reads) == 2


def test_error_or_kill_switch_reads_every_queue(db, monkeypatch):
    import work_pulse

    def boom(_group):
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


# ── the one-minute queues ───────────────────────────────────────────────────────

PAST, SOON = datetime.utcnow() - timedelta(minutes=1), datetime.utcnow() + timedelta(hours=5)


@pytest.fixture
def clean(db):
    import models as m
    tables = (m.Reminder, m.ScheduledModAction, m.PendingVerification, m.ScheduledMessage, m.Poll, m.GuildEvent,
              m.BotDm, m.GiveawayEntry, m.Giveaway, m.QuizRound, m.QuizConfig, m.TempRole, m.ServerCounter,
              m.NightLock, m.GameRound, m.SocialAlert)

    def wipe():
        db.rollback()
        for t in tables:
            db.query(t).delete()
        db.query(m.GuildSettings).update({"commands_dirty": False})
        db.commit()
    wipe()
    yield db
    wipe()


def fill(row):
    """Give every required column without a default some value, so only the tested fields matter."""
    from sqlalchemy import inspect as sa_inspect
    for col in sa_inspect(type(row)).columns:
        if col.nullable or col.default is not None or col.server_default is not None:
            continue
        if getattr(row, col.key, None) is None and not (col.primary_key and col.autoincrement is True):
            kind = col.type.python_type
            setattr(row, col.key, G if col.key == "guild_id" else SOON if kind is datetime
                    else kind() if kind in (dict, list) else kind(1))
    return row


CASES = [
    ("reminders", "Reminder", dict(delivered=False, due_at=PAST), dict(delivered=False, due_at=SOON)),
    ("mod_actions", "ScheduledModAction", dict(done=False, due_at=PAST), dict(done=True, due_at=PAST)),
    ("verification", "PendingVerification", dict(expires_at=PAST), dict(expires_at=SOON)),
    ("messages", "ScheduledMessage", dict(enabled=True, next_run_at=PAST), dict(enabled=False, next_run_at=PAST)),
    ("polls", "Poll", dict(status="pending", needs_post=True), dict(status="ended", needs_post=False)),
    ("polls", "Poll", dict(status="open", needs_post=False, ends_at=PAST),
     dict(status="open", needs_post=False, ends_at=SOON)),
    ("events", "GuildEvent", dict(status="pending", needs_create=True, start_at=SOON),
     dict(status="done", needs_create=False, start_at=PAST)),
    ("events", "GuildEvent", dict(status="created", needs_create=False, start_at=PAST, remind_minutes=0),
     dict(status="created", needs_create=False, start_at=SOON, remind_minutes=0)),
    ("events", "GuildEvent", dict(status="created", needs_create=False, start_at=SOON, remind_minutes=30,
                                  reminded=False), None),
    ("dms", "BotDm", dict(status="pending", next_try_at=PAST), dict(status="sent", next_try_at=PAST)),
    ("dms", "BotDm", dict(status="sending", next_try_at=PAST), None),
    ("giveaways", "Giveaway", dict(status="active", ends_at=SOON), dict(status="cancelled", ends_at=PAST)),
    ("giveaways", "Giveaway", dict(status="ended", ends_at=PAST, announce_at=PAST),
     dict(status="ended", ends_at=PAST, announce_at=None)),
    ("quizzes", "QuizRound", dict(status="scheduled", post_at=PAST), dict(status="scheduled", post_at=SOON)),
    ("quizzes", "QuizRound", dict(status="live"), dict(status="ended")),
    ("quizzes", "QuizConfig", dict(auto=True, next_at=PAST), dict(auto=False, next_at=PAST)),
    ("temp_roles", "TempRole", dict(status="active", ends_at=PAST), dict(status="active", ends_at=SOON)),
    ("counters", "ServerCounter", dict(problem=None, checked_at=PAST - timedelta(minutes=10)),
     dict(problem=None, checked_at=PAST)),
    ("night_mode", "NightLock", {}, None),
    ("games", "GameRound", dict(status="live", ends_at=PAST), dict(status="live", ends_at=SOON)),
    ("social", "SocialAlert", dict(active=True, next_check_at=PAST), dict(active=True, next_check_at=SOON)),
]


def minute_on():
    import work_pulse
    work_pulse.reset()
    return {q for q, v in work_pulse._read("minute").items() if v}


@pytest.mark.parametrize("queue,model,due,idle", CASES, ids=[f"{c[0]}-{i}" for i, c in enumerate(CASES)])
def test_minute_queue_flags(clean, queue, model, due, idle):
    import models
    assert minute_on() == set()
    if idle is not None:
        row = fill(getattr(models, model)(**idle))
        clean.add(row)
        clean.commit()
        assert minute_on() == set()
        clean.delete(row)
        clean.commit()
    clean.add(fill(getattr(models, model)(**due)))
    clean.commit()
    assert minute_on() == {queue}


def test_every_minute_queue_is_covered():
    import work_pulse
    assert set(work_pulse.QUEUES["minute"]) == {c[0] for c in CASES} | {"commands", "campaign_roles"}


def test_campaign_role_and_command_flags(clean):
    from models import CampaignSubmission, GuildSettings
    import campaign_roles
    plain, paid = campaign(settings={}), campaign(settings={"reward_role_id": "77"})
    clean.add_all([plain, paid])
    clean.flush()
    paid_id = paid.id
    clean.add(CampaignSubmission(campaign_id=plain.id, user_id=1, status="verified"))
    clean.commit()
    assert minute_on() == set() and campaign_roles.pending(clean, [G]) == []
    clean.add(CampaignSubmission(campaign_id=paid_id, user_id=1, status="verified"))
    gs = clean.get(GuildSettings, G) or GuildSettings(guild_id=G)
    gs.commands_dirty = True
    clean.add(gs)
    clean.commit()
    assert minute_on() == {"campaign_roles", "commands"} and campaign_roles.pending(clean, [G])


# ── one failed pass must not end a loop ─────────────────────────────────────────

def test_loop_survives_backs_off_and_waits_for_a_writable_database(monkeypatch):
    import bot_core
    from types import SimpleNamespace as NS
    runs, writable, broken, clock = [], [False], [True], [1000.0]

    async def tick(self):
        runs.append(clock[0])
        if broken[0]:
            raise RuntimeError("cannot execute UPDATE in a read-only transaction")
    monkeypatch.setattr(bot_core, "_db_writable", lambda _id: writable[0])
    monkeypatch.setattr(bot_core.time, "monotonic", lambda: clock[0])
    safe, bot = bot_core._survives_errors(tick), NS(custom_bot_id=None)

    def minutes(n):
        for _ in range(n):
            asyncio.run(safe(bot))
            clock[0] += 60
    minutes(10)                         # fails once without raising; read-only: not repeated
    assert len(runs) == 1
    writable[0] = True                  # writes work but the pass itself keeps failing
    runs.clear()
    minutes(120)
    assert len(runs) == 4               # after 0, 5, 20 and 80 min, not 120 repeats
    broken[0] = False
    minutes(61)
    runs.clear()
    minutes(5)
    assert len(runs) == 5               # healthy: every minute again


def test_the_loops_that_used_to_die_are_protected():
    import bot_core
    for name in ("voice_loop", "resync_commands", "post_campaigns", "deliver_reminders",
                 "process_mod_actions", "content_loop"):
        assert hasattr(getattr(bot_core.CoreMixin, name).coro, "__wrapped__"), name
