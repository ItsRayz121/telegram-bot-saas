"""Analytics > Overview: tap a 'Leaves per day' bar to see who left that day."""
import os
import sys
import tempfile
from datetime import datetime, timedelta

_DB = os.path.join(tempfile.mkdtemp(), "left.db")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_DB}")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

OWNER, STRANGER, G, OTHER = 8101, 8102, 8110, 8111
DAY = datetime(2026, 12, 4, 15, 0)


@pytest.fixture(scope="module")
def world():
    import app as appmod
    import auth
    from config import Config
    from database import SessionLocal, init_db
    from models import Guild, Member, User, UserGuild
    init_db()
    db = SessionLocal()
    db.add_all([User(id=OWNER, username="o"), User(id=STRANGER, username="s")])
    db.flush()
    db.add_all([Guild(id=G, name="A", owner_id=OWNER), Guild(id=OTHER, name="B", owner_id=OWNER)])
    db.flush()
    db.add(UserGuild(user_id=OWNER, guild_id=G, can_manage=True, is_owner=True))
    db.add_all([
        Member(guild_id=G, user_id=1, username="mav_1k", removed_at=DAY, removed_reason="left"),
        Member(guild_id=G, user_id=2, username="spammer", removed_at=DAY + timedelta(hours=2), removed_reason="banned"),
        Member(guild_id=G, user_id=3, username="yesterday", removed_at=DAY - timedelta(days=1), removed_reason="left"),
        Member(guild_id=G, user_id=4, username="still_here"),
        Member(guild_id=OTHER, user_id=5, username="other_server", removed_at=DAY, removed_reason="left"),
    ])
    db.commit()
    db.close()

    def c(uid):
        cl = appmod.app.test_client()
        cl.set_cookie(Config.SESSION_COOKIE_NAME, auth._issue_session(uid))
        return cl
    return {OWNER: c(OWNER), STRANGER: c(STRANGER)}


def test_lists_only_that_server_and_that_day(world):
    d = world[OWNER].get(f"/api/guilds/{G}/analytics/left?date=2026-12-04").get_json()
    names = [m["username"] for m in d["members"]]
    assert names == ["spammer", "mav_1k"]           # newest first
    assert d["members"][0]["status"] == "banned"
    assert d["date"] == "2026-12-04"


def test_bad_date_and_strangers(world):
    assert world[OWNER].get(f"/api/guilds/{G}/analytics/left?date=yesterday").status_code == 400
    assert world[STRANGER].get(f"/api/guilds/{G}/analytics/left?date=2026-12-04").status_code in (401, 403, 404)
