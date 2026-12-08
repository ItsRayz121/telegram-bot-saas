"""'First five minutes' setup checklist: steps read from settings, dismiss per server."""
import os
import sys
import tempfile

os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "setup.db"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

OWNER, STRANGER, G = 86811, 86812, 86890
B = "/api/guilds/%d/setup-checklist" % G


@pytest.fixture(scope="module")
def world():
    import app as appmod
    import auth
    from config import Config
    from database import SessionLocal, init_db
    from models import Guild, User, UserGuild
    init_db()
    db = SessionLocal()
    db.add_all([User(id=OWNER, username="o"), User(id=STRANGER, username="s")])
    db.flush()
    db.add(Guild(id=G, name="S", owner_id=OWNER, bot_present=True))
    db.flush()
    db.add(UserGuild(user_id=OWNER, guild_id=G, can_manage=True, is_owner=True))
    db.commit()
    db.close()

    def c(uid):
        cl = appmod.app.test_client()
        cl.set_cookie(Config.SESSION_COOKIE_NAME, auth._issue_session(uid))
        return cl
    return {OWNER: c(OWNER), STRANGER: c(STRANGER)}


def test_fresh_server_has_nothing_done(world):
    r = world[OWNER].get(B)
    assert r.status_code == 200
    d = r.get_json()
    assert (d["log_channel"], d["moderation"], d["welcome"], d["dismissed"]) == (False, False, False, False)


def test_steps_turn_done_from_settings(world):
    import protection
    import settings as settings_mod
    from database import SessionLocal
    from sqlalchemy.orm.attributes import flag_modified
    db = SessionLocal()
    mod = protection.get_or_create(db, G)
    mod.cf_enabled = True
    extra = dict(mod.extra or {})
    extra["mod_log"] = {"enabled": True, "channel_id": "123"}
    mod.extra = extra
    flag_modified(mod, "extra")
    gs = settings_mod.get_or_create(db, G)
    gs.welcome_enabled = True
    gs.welcome_channel_id = 55
    db.commit()
    db.close()
    d = world[OWNER].get(B).get_json()
    assert d["log_channel"] and d["moderation"] and d["welcome"]


def test_dismiss_and_restore(world):
    assert world[OWNER].post(B + "/dismiss", json={}).get_json() == {"dismissed": True}
    assert world[OWNER].get(B).get_json()["dismissed"] is True
    world[OWNER].post(B + "/dismiss", json={"dismissed": False})
    assert world[OWNER].get(B).get_json()["dismissed"] is False


def test_strangers_are_refused(world):
    assert world[STRANGER].get(B).status_code == 403
    assert world[STRANGER].post(B + "/dismiss").status_code == 403
