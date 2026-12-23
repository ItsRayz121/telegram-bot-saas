"""settings_scan: one shared DB read per TTL window, cleared by this process's writes."""
import os
import sys
import tempfile

os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "scan.db"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

OWNER, G = 91001, 91002


@pytest.fixture(scope="module", autouse=True)
def seeded():
    from database import SessionLocal, init_db
    from models import Guild, GuildSettings, ModerationSettings, User
    init_db()
    db = SessionLocal()
    if db.get(User, OWNER) is None:
        db.add(User(id=OWNER, username="o"))
        db.flush()
        db.add(Guild(id=G, name="Scan", owner_id=OWNER, plan="free"))
        db.flush()
    gs = db.get(GuildSettings, G) or GuildSettings(guild_id=G)
    gs.extra = {"tickets": {"needs_post": True}}
    db.merge(gs)
    ms = db.get(ModerationSettings, G) or ModerationSettings(guild_id=G)
    ms.extra = {"automod": {"native_sync": {"dirty": True}}}
    db.merge(ms)
    db.commit()
    db.close()
    SessionLocal.remove()


def _count_scans(monkeypatch):
    import settings_scan
    calls = []
    real = settings_scan._scan
    monkeypatch.setattr(settings_scan, "_scan", lambda model: calls.append(model) or real(model))
    return calls


def _extra_of(rows, gid):
    return next(extra for g, extra in rows if g == gid)


def test_repeat_reads_share_one_db_query(monkeypatch):
    import settings_scan
    calls = _count_scans(monkeypatch)
    a = settings_scan.guild_extras()
    b = settings_scan.guild_extras()
    settings_scan.moderation_extras()
    settings_scan.moderation_extras()
    assert len(calls) == 2            # one per table, not one per call
    assert _extra_of(a, G) == _extra_of(b, G) == {"tickets": {"needs_post": True}}


def test_callers_get_copies(monkeypatch):
    import settings_scan
    _extra_of(settings_scan.guild_extras(), G)["tickets"]["needs_post"] = False
    assert _extra_of(settings_scan.guild_extras(), G)["tickets"]["needs_post"] is True


def test_orm_write_clears_the_cache(monkeypatch):
    import settings_scan
    from database import SessionLocal
    from models import GuildSettings
    calls = _count_scans(monkeypatch)
    settings_scan.guild_extras()
    db = SessionLocal()
    row = db.get(GuildSettings, G)
    row.extra = {"tickets": {"needs_post": False}}
    db.commit()
    db.close()
    SessionLocal.remove()
    assert _extra_of(settings_scan.guild_extras(), G) == {"tickets": {"needs_post": False}}
    assert len(calls) == 2
    # restore for other tests
    db = SessionLocal()
    db.get(GuildSettings, G).extra = {"tickets": {"needs_post": True}}
    db.commit()
    db.close()
    SessionLocal.remove()


def test_ttl_expiry_rereads(monkeypatch):
    import settings_scan
    calls = _count_scans(monkeypatch)
    clock = [1000.0]
    monkeypatch.setattr(settings_scan.time, "monotonic", lambda: clock[0])
    settings_scan.guild_extras()
    clock[0] += 9.9
    settings_scan.guild_extras()
    clock[0] += 0.2               # past the 10 s default
    settings_scan.guild_extras()
    assert len(calls) == 2


def test_kill_switch_reads_every_time(monkeypatch):
    import settings_scan
    monkeypatch.setenv("SETTINGS_SCAN_CACHE_SECONDS", "0")
    calls = _count_scans(monkeypatch)
    settings_scan.guild_extras()
    settings_scan.guild_extras()
    assert len(calls) == 2


def test_pending_helpers_use_the_shared_read(monkeypatch):
    import automod_sync
    import self_roles
    import settings_scan
    import tickets
    calls = _count_scans(monkeypatch)
    assert (G, "post") in tickets.pending_panels()
    tickets.auto_close_candidates()
    self_roles.pending_actions()
    assert G in automod_sync.pending_guilds()
    assert [c.__name__ for c in calls] == ["GuildSettings", "ModerationSettings"]
