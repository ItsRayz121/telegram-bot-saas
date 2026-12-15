"""Night mode (night_mode.py): the window, closing and reopening channels exactly as they were,
retry caps, the kill switch and the dashboard."""
import os
import sys
import tempfile
from datetime import datetime

os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "nm.db"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402
import requests  # noqa: E402

import night_mode  # noqa: E402

OWNER, STRANGER = 6701, 6702
G = 6711
CH_A, CH_B = 67211, 67212            # CH_A has its own @everyone overwrite, CH_B none
URL = f"/api/guilds/{G}/night-mode"
NIGHT = datetime(2026, 12, 14, 23, 30)      # a Monday, UTC
DAY = datetime(2026, 12, 15, 9, 0)


@pytest.fixture(scope="module")
def app():
    import app as appmod
    from database import SessionLocal, init_db
    from models import Guild, User, UserGuild
    init_db()
    db = SessionLocal()
    db.add_all([User(id=u, username=f"u{u}") for u in (OWNER, STRANGER)])
    db.flush()
    db.add(Guild(id=G, name="Night server", owner_id=OWNER, bot_present=True))
    db.flush()
    db.add(UserGuild(user_id=OWNER, guild_id=G, is_owner=True, can_manage=True))
    db.commit()
    db.close()
    SessionLocal.remove()
    return appmod.create_app()


class FakeDiscord:
    def __init__(self):
        self.overwrites = {str(CH_A): {"allow": str(1 << 10), "deny": "0"}, str(CH_B): None}
        self.posts, self.fail_put, self.fail_delete = [], 0, 0

    def channels(self, guild_id, token=None):
        out = []
        for cid, ow in self.overwrites.items():
            po = [{"id": str(G), "type": 0, **ow}] if ow else []
            out.append({"id": cid, "name": f"c{cid}", "type": 0, "permission_overwrites": po})
        return out

    def _boom(self, code):
        resp = requests.Response()
        resp.status_code = code
        raise requests.HTTPError(response=resp)

    def put(self, channel_id, role_id, allow, deny, token=None, reason=None):
        if self.fail_put:
            self.fail_put -= 1
            self._boom(403)
        self.overwrites[str(channel_id)] = {"allow": str(allow), "deny": str(deny)}

    def delete(self, channel_id, role_id, token=None, reason=None):
        if self.fail_delete:
            self.fail_delete -= 1
            self._boom(500)
        self.overwrites[str(channel_id)] = None

    def post(self, channel_id, token, content, *a, **k):
        self.posts.append((channel_id, content))
        return {"id": "1"}


@pytest.fixture(autouse=True)
def env(app, monkeypatch):
    import auth
    from config import Config
    from database import SessionLocal
    from models import GuildSettings, NightLock, UserNotification as Notification
    import discord_api
    db = SessionLocal()
    db.query(NightLock).delete()
    db.query(Notification).filter_by(user_id=OWNER).delete()
    row = db.get(GuildSettings, G)
    if row is not None:
        row.extra = {}
    db.commit()
    db.close()
    SessionLocal.remove()
    monkeypatch.delenv("NIGHT_MODE", raising=False)
    fake = FakeDiscord()
    monkeypatch.setattr(discord_api, "get_guild_channels", fake.channels)
    monkeypatch.setattr(discord_api, "set_channel_overwrite", fake.put)
    monkeypatch.setattr(discord_api, "delete_channel_overwrite", fake.delete)
    monkeypatch.setattr(discord_api, "post_message", fake.post)

    def client(uid):
        c = app.test_client()
        c.set_cookie(Config.SESSION_COOKIE_NAME, auth._issue_session(uid))
        return c
    fake.owner, fake.stranger = client(OWNER), client(STRANGER)
    return fake


def turn_on(env, **extra):
    body = {"enabled": True, "start": "23:00", "end": "07:00", "timezone": "UTC",
            "channel_ids": [str(CH_A), str(CH_B)], **extra}
    return env.owner.put(URL, json=body)


def _lock():
    from database import SessionLocal
    from models import NightLock
    db = SessionLocal()
    try:
        return db.get(NightLock, G)
    finally:
        db.close()
        SessionLocal.remove()


def test_window_past_midnight_belongs_to_the_day_it_starts():
    cfg = night_mode.config({"start": "23:00", "end": "07:00", "days": [0], "timezone": "UTC"})   # Mondays
    assert night_mode.should_be_closed(cfg, datetime(2026, 12, 14, 23, 30))      # Monday night
    assert night_mode.should_be_closed(cfg, datetime(2026, 12, 15, 6, 59))       # the same night, Tuesday morning
    assert not night_mode.should_be_closed(cfg, datetime(2026, 12, 15, 23, 30))  # Tuesday night
    tokyo = night_mode.config({"start": "22:00", "end": "06:00", "timezone": "Asia/Tokyo"})
    assert night_mode.should_be_closed(tokyo, datetime(2026, 12, 14, 14, 0))     # 23:00 in Tokyo


def test_closes_then_reopens_exactly_as_before(env):
    assert turn_on(env).status_code == 200
    before = dict(env.overwrites)
    assert night_mode.run_due(NIGHT) == 1
    a = env.overwrites[str(CH_A)]
    assert int(a["deny"]) & night_mode.SEND and int(a["allow"]) == 1 << 10   # its own allow kept, send denied
    assert int(env.overwrites[str(CH_B)]["deny"]) & night_mode.SEND
    assert len(env.posts) == 2 and env.owner.get(URL).get_json()["closed"] is True
    assert night_mode.run_due(NIGHT) == 0                                     # already closed: nothing again
    assert night_mode.run_due(DAY) == 1
    assert env.overwrites == before                                           # CH_B has no overwrite again
    assert len(env.posts) == 4 and _lock().state == "open"


def test_close_gives_up_after_three_tries_and_tells_the_owner(env):
    from database import SessionLocal
    from models import UserNotification as Notification
    turn_on(env)
    env.fail_put = 99
    for minute in (0, 5, 10):
        night_mode.run_due(NIGHT.replace(minute=minute + 30 if minute < 30 else minute))
    lock = _lock()
    assert lock.state == "skipped" and not lock.saved
    db = SessionLocal()
    assert db.query(Notification).filter_by(user_id=OWNER).count() == 1
    db.close()
    SessionLocal.remove()
    assert night_mode.run_due(NIGHT.replace(minute=50)) == 0                 # skipped for the rest of the night


def test_reopen_keeps_trying_until_it_works(env):
    turn_on(env)
    night_mode.run_due(NIGHT)
    env.fail_delete = 1
    assert night_mode.run_due(DAY) == 0
    assert _lock().saved                                                     # still owes CH_B
    assert night_mode.run_due(DAY.replace(minute=2)) == 0                    # waits 5 minutes
    assert night_mode.run_due(DAY.replace(minute=6)) == 1
    assert env.overwrites[str(CH_B)] is None and not _lock().saved


def test_kill_switch_never_closes_but_still_opens(env, monkeypatch):
    turn_on(env)
    night_mode.run_due(NIGHT)
    monkeypatch.setenv("NIGHT_MODE", "off")
    assert night_mode.run_due(NIGHT.replace(minute=40)) == 1                 # opens at once
    assert env.overwrites[str(CH_B)] is None
    assert night_mode.run_due(NIGHT.replace(minute=45)) == 0


def test_turning_off_reopens_and_forgets(env):
    turn_on(env)
    night_mode.run_due(NIGHT)
    env.owner.put(URL, json={"enabled": False, "start": "23:00", "end": "07:00", "channel_ids": [str(CH_A)]})
    assert night_mode.run_due(NIGHT.replace(minute=40)) == 1
    night_mode.run_due(NIGHT.replace(minute=41))
    assert _lock() is None


def test_dashboard_checks(env):
    assert env.stranger.get(URL).status_code == 403
    r = env.owner.put(URL, json={"enabled": True, "start": "23:00", "end": "23:00", "channel_ids": [str(CH_A)]})
    assert r.status_code == 400
    r = env.owner.put(URL, json={"enabled": True, "start": "23:00", "end": "07:00", "channel_ids": ["999"]})
    assert r.status_code == 400 and "text channel" in r.get_json()["message"]
    r = env.owner.put(URL, json={"enabled": True, "start": "23:00", "end": "07:00", "channel_ids": []})
    assert r.status_code == 400


def test_a_crash_while_locking_never_loses_the_original(env, monkeypatch):
    """The "before" is saved first: if the process dies mid-lock, reopening still restores it."""
    import discord_api
    turn_on(env)
    original = dict(env.overwrites)

    def dies_after_locking(channel_id, *a, **k):
        env.put(channel_id, *a, **k)
        raise RuntimeError("worker killed")
    monkeypatch.setattr(discord_api, "set_channel_overwrite", dies_after_locking)
    night_mode.run_due(NIGHT)
    assert str(CH_A) in (_lock().saved or {})                                # committed before the lock
    monkeypatch.setattr(discord_api, "set_channel_overwrite", env.put)
    night_mode.run_due(NIGHT.replace(minute=40))                             # finishes CH_B, keeps CH_A's true "before"
    night_mode.run_due(DAY)
    assert env.overwrites == original


def test_reopen_stops_after_five_tries_and_a_save_tries_again(env):
    from datetime import timedelta
    from database import SessionLocal
    from models import UserNotification as Notification
    turn_on(env)
    night_mode.run_due(NIGHT)
    env.fail_delete = 99
    t = DAY
    for _ in range(night_mode.REOPEN_TRIES):
        night_mode.run_due(t)
        t += timedelta(minutes=6)
    assert _lock().state == "stuck" and _lock().saved
    calls = env.fail_delete
    night_mode.run_due(t + timedelta(hours=2))
    assert env.fail_delete == calls                                          # no more tries on its own
    db = SessionLocal()
    assert db.query(Notification).filter_by(user_id=OWNER).count() == 1
    db.close()
    SessionLocal.remove()
    env.fail_delete = 0
    assert env.owner.get(URL).get_json()["state"] == "stuck"
    turn_on(env)                                                             # the owner presses Save
    assert night_mode.run_due(t + timedelta(hours=2, minutes=1)) == 1
    assert env.overwrites[str(CH_B)] is None and not _lock().saved


def test_the_closing_notice_goes_out_before_the_lock(env, monkeypatch):
    import discord_api
    seen = []

    def post(channel_id, token, content, *a, **k):
        ow = env.overwrites[str(channel_id)]
        seen.append(bool(ow and int(ow["deny"]) & night_mode.SEND))              # locked already?
        return {"id": "1"}
    monkeypatch.setattr(discord_api, "post_message", post)
    turn_on(env)
    night_mode.run_due(NIGHT)
    assert seen == [False, False]
