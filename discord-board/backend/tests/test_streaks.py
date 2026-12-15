"""Activity streaks (streaks.py): counting days, milestones and XP, time zones, the dashboard, highlights."""
import os
import sys
import tempfile
from datetime import datetime, timedelta

os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "st.db"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

import streaks  # noqa: E402

OWNER, STRANGER = 6681, 6682
G = 6691
ON = {"enabled": True, "announce": True, "timezone": "UTC", "milestones": [{"days": 2, "xp": 0}, {"days": 3, "xp": 40}]}
D0 = datetime(2026, 12, 10, 12, 0)


@pytest.fixture(scope="module")
def app():
    import app as appmod
    from database import SessionLocal, init_db
    from models import Guild, User, UserGuild
    init_db()
    db = SessionLocal()
    db.add_all([User(id=u, username=f"u{u}") for u in (OWNER, STRANGER)])
    db.flush()
    db.add(Guild(id=G, name="Streak server", owner_id=OWNER, bot_present=True))
    db.flush()
    db.add(UserGuild(user_id=OWNER, guild_id=G, is_owner=True, can_manage=True))
    db.commit()
    db.close()
    SessionLocal.remove()
    return appmod.create_app()


@pytest.fixture(autouse=True)
def env(app, monkeypatch):
    import auth
    from config import Config
    from database import SessionLocal
    from models import ActivityStreak, Member, QuizAnswer, RewardRedemption, XpEvent
    db = SessionLocal()
    for m in (ActivityStreak, QuizAnswer, RewardRedemption, XpEvent):
        db.query(m).delete()
    db.query(Member).filter_by(guild_id=G).delete()
    db.commit()
    db.close()
    SessionLocal.remove()
    monkeypatch.delenv("STREAKS_ENABLED", raising=False)
    streaks._seen.clear()

    def client(uid):
        c = app.test_client()
        c.set_cookie(Config.SESSION_COOKIE_NAME, auth._issue_session(uid))
        return c
    return client(OWNER), client(STRANGER)


URL = f"/api/guilds/{G}/streaks"


def day(n, uid=7, cfg=ON, hour=0):
    return streaks.touch(G, uid, "ann", cfg, D0 + timedelta(days=n, hours=hour))


def _row():
    from database import SessionLocal
    from models import ActivityStreak
    db = SessionLocal()
    try:
        r = db.query(ActivityStreak).filter_by(guild_id=G).one()
        return r.current, r.best
    finally:
        db.close()
        SessionLocal.remove()


def _xp(uid=7):
    from database import SessionLocal
    from models import Member
    db = SessionLocal()
    try:
        m = db.get(Member, (G, uid))
        return m.xp if m else 0
    finally:
        db.close()
        SessionLocal.remove()


def test_settings_are_checked(env):
    owner, stranger = env
    assert owner.put(URL, json={"enabled": True, "milestones": [{"days": 1, "xp": 5}]}).status_code == 400
    assert owner.put(URL, json={"enabled": True, "milestones": [{"days": 5, "xp": 5}, {"days": 5, "xp": 9}]}).status_code == 400
    assert owner.put(URL, json={"enabled": True, "timezone": "Mars/Base", "milestones": []}).status_code == 400
    r = owner.put(URL, json={"enabled": True, "timezone": "Asia/Tokyo", "milestones": [{"days": 30, "xp": 9}, {"days": 7, "xp": 2}]})
    assert r.status_code == 200
    s = r.get_json()["settings"]
    assert s["timezone"] == "Asia/Tokyo" and [m["days"] for m in s["milestones"]] == [7, 30]
    assert stranger.get(URL).status_code in (403, 404)


def test_days_in_a_row_milestones_and_xp(env):
    assert day(0) is None
    assert day(0, hour=5) is None
    note = day(1)
    assert "2 days in a row" in note and "XP" not in note
    streaks._seen.clear()
    assert day(1, hour=3) is None                     # same day, even after a restart
    note = day(2)
    assert "3 days in a row" in note and "+40 XP" in note
    assert _row() == (3, 3) and _xp() == 40
    assert day(5) is None
    assert _row() == (1, 3)


def test_time_zone_quiet_and_kill_switch(env, monkeypatch):
    tokyo = {**ON, "timezone": "Asia/Tokyo", "announce": False}
    streaks.touch(G, 7, "ann", tokyo, D0 + timedelta(hours=10))   # 11 Dec in Tokyo
    streaks.touch(G, 7, "ann", tokyo, D0 + timedelta(hours=22))   # still 11 Dec in Tokyo
    assert _row() == (1, 1)
    assert streaks.touch(G, 7, "ann", tokyo, D0 + timedelta(days=1, hours=10)) is None   # 12 Dec: quiet milestone
    assert _row() == (2, 2)
    monkeypatch.setenv("STREAKS_ENABLED", "0")
    assert streaks.touch(G, 7, "ann", tokyo, D0 + timedelta(days=2, hours=10)) is None
    assert _row() == (2, 2)
    assert day(0, cfg={}) is None


def test_dashboard_and_highlights(env):
    from database import SessionLocal
    from models import QuizAnswer, RewardRedemption
    owner, _ = env
    for n in range(3):
        day(n)
        day(n, uid=8)
    db = SessionLocal()
    db.add(QuizAnswer(round_id=1, guild_id=G, user_id=7, name="*ann*", choice=0, is_correct=True))
    db.add(RewardRedemption(reward_id=1, guild_id=G, user_id=7, reward_name="X", cost=1, status="done"))
    db.commit()
    db.close()
    SessionLocal.remove()
    data = owner.get(URL).get_json()
    assert len(data["best"]) == 2 and data["best"][0]["days"] == 3
    lines = streaks.highlights(G, 7)
    assert any(line.startswith("🧠 Quiz: \\*ann\\* 1 right") for line in lines)
    assert "🛍 Rewards bought: 1" in lines
