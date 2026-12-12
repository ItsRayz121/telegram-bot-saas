"""Social alerts (social_alerts.py): dashboard, plan limit, posting with the right bot, failures."""
import os
import sys
import tempfile
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "sa.db"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402
import requests  # noqa: E402

import discord_api  # noqa: E402
import social_alerts  # noqa: E402
import social_feeds as feeds  # noqa: E402

OWNER, STRANGER = 8201, 8202
G, CUSTOM, PRO = 8301, 8302, 8303
NOW = datetime.utcnow() + timedelta(minutes=30)


@pytest.fixture(scope="module")
def app():
    import app as appmod
    from database import SessionLocal, init_db
    from models import CustomBot, Guild, User, UserGuild
    init_db()
    db = SessionLocal()
    db.add_all([User(id=u, username=f"u{u}") for u in (OWNER, STRANGER, 8203)])
    db.flush()
    db.add(CustomBot(id=83, owner_user_id=OWNER, application_id=2, bot_user_id=84, token_encrypted="x"))
    for gid in (G, CUSTOM, PRO):
        db.add(Guild(id=gid, name=f"S{gid}", owner_id=8203 if gid == PRO else OWNER, bot_present=gid != CUSTOM,
                     plan="pro" if gid == PRO else "free", custom_bot_id=83 if gid == CUSTOM else None))
        db.flush()
        db.add(UserGuild(user_id=OWNER, guild_id=gid, is_owner=True, can_manage=True))
    db.commit()
    db.close()
    SessionLocal.remove()
    return appmod.create_app()


@pytest.fixture(autouse=True)
def env(app, monkeypatch):
    import auth
    import team_direct
    from config import Config
    from database import SessionLocal
    from models import SocialAlert, UserNotification
    db = SessionLocal()
    for m in (SocialAlert, UserNotification):
        db.query(m).delete()
    db.commit()
    db.close()
    SessionLocal.remove()
    monkeypatch.delenv("SOCIAL_ALERTS_ENABLED", raising=False)
    e = NS(sent=[], status=None, posts=[], reads=0)

    def token(db, guild):
        return f"tok{guild.custom_bot_id or ''}"

    def post(cid, tok, text, components=None, ping_role=None):
        if e.status:
            raise requests.HTTPError(response=NS(status_code=e.status))
        e.sent.append((cid, tok, text, ping_role))

    def fetch(kind, key, x=""):
        e.reads += 1
        if isinstance(e.posts, Exception):
            raise e.posts
        return list(e.posts)
    monkeypatch.setattr(team_direct, "bot_token_for", token)
    monkeypatch.setattr(social_alerts, "bot_token_for", token)
    monkeypatch.setattr(discord_api, "post_message", post)
    monkeypatch.setattr(discord_api, "get_guild_channels", lambda gid, token=None: [{"id": "5", "type": 0}, {"id": "6", "type": 2}])
    monkeypatch.setattr(feeds, "fetch", fetch)
    monkeypatch.setattr(feeds, "resolve", lambda kind, text, x="": (text.lower(), text))

    def client(uid):
        c = app.test_client()
        c.set_cookie(Config.SESSION_COOKIE_NAME, auth._issue_session(uid))
        return c
    e.owner, e.stranger = client(OWNER), client(STRANGER)
    return e


def _url(gid, path=""):
    return f"/api/guilds/{gid}/social-alerts{path}"


def _add(e, gid=G, source="Blog", **kw):
    r = e.owner.post(_url(gid), json={"kind": "rss", "source": source, "channel_id": "5", **kw})
    assert r.status_code == 201, r.get_json()
    return r.get_json()["alert"]["id"]


def _alert(e, gid=G):
    return e.owner.get(_url(gid)).get_json()["alerts"][0]


def _post(i, hours=1):
    return feeds.Post(str(i), f"t{i}", f"https://e.example/{i}", NOW - timedelta(hours=hours))


@pytest.mark.parametrize("gid,token", [(G, "tok"), (CUSTOM, "tok83")])
def test_posts_only_what_is_new_with_the_right_bot(env, gid, token):
    _add(env, gid, role_id="77", template="{title} {link}")
    env.posts = [_post(1)]
    assert social_alerts.run_due(NOW) == {"checked": 1, "sent": 0}          # the starting point
    env.posts = [_post(3), _post(2), _post(1)]
    assert social_alerts.run_due(NOW)["checked"] == 0                       # not due again yet
    assert social_alerts.run_due(NOW + timedelta(minutes=16)) == {"checked": 1, "sent": 2}
    assert env.sent == [(5, token, f"<@&77> t{i} https://e.example/{i}", 77) for i in (2, 3)]
    assert social_alerts.run_due(NOW + timedelta(minutes=40))["sent"] == 0
    assert _alert(env, gid)["last_posted_at"]


def test_one_read_for_everyone_following_the_same_source(env):
    _add(env, G)
    _add(env, CUSTOM)
    assert social_alerts.run_due(NOW)["checked"] == 2 and env.reads == 1


def test_plan_limit(env):
    first = _add(env)
    r = env.owner.post(_url(G), json={"kind": "rss", "source": "Other", "channel_id": "5"})
    assert r.status_code == 402 and r.get_json()["error"] == "plan_limit_reached"
    assert env.owner.put(_url(G, f"/{first}"), json={"active": False}).status_code == 200
    _add(env, source="Other")
    assert env.owner.put(_url(G, f"/{first}"), json={"active": True}).status_code == 402
    for i in range(10):
        _add(env, PRO, f"b{i}")
    assert env.owner.post(_url(PRO), json={"kind": "rss", "source": "z", "channel_id": "5"}).status_code == 402


@pytest.mark.parametrize("body", [{"channel_id": "6"}, {"channel_id": "999"}, {"channel_id": ""}, {"role_id": str(G)},
                                  {"kind": "twitch"}, {"kind": "nope"}])
def test_refuses_bad_input(env, body):
    r = env.owner.post(_url(G), json={"kind": "rss", "source": "Blog", "channel_id": "5", **body})
    assert r.status_code == 400 and r.get_json()["message"]


def test_five_failures_then_one_notice(env):
    from database import SessionLocal
    from models import SocialAlert, UserNotification
    _add(env)
    env.posts = feeds.FeedError("That website couldn't be found.")
    now = NOW
    for n in range(1, 6):
        assert social_alerts.run_due(now)["checked"] == 1
        db = SessionLocal()
        row = db.query(SocialAlert).one()
        assert (row.failures, row.active) == (n, n < 5)
        now = row.next_check_at + timedelta(seconds=1)
        SessionLocal.remove()
    assert social_alerts.run_due(now + timedelta(days=9))["checked"] == 0
    assert SessionLocal().query(UserNotification).filter_by(user_id=OWNER).count() == 1
    SessionLocal.remove()


def test_refused_post_is_tried_again_or_stops(env):
    _add(env)
    social_alerts.run_due(NOW)
    env.posts, env.status = [_post(1)], 500
    t = NOW + timedelta(minutes=16)
    assert social_alerts.run_due(t)["sent"] == 0
    env.status = None
    assert social_alerts.run_due(t + timedelta(minutes=16))["sent"] == 1    # not lost
    env.posts, env.status = [_post(2)], 403
    social_alerts.run_due(t + timedelta(hours=3))
    a = _alert(env)
    assert not a["active"] and "can't post" in a["last_error"]


def test_kill_switch_access_test_and_delete(env, monkeypatch):
    aid = _add(env)
    assert env.stranger.get(_url(G)).status_code == 403
    assert env.owner.put(_url(CUSTOM, f"/{aid}"), json={"active": False}).status_code == 404    # another server's
    assert env.owner.post(_url(G, f"/{aid}/test")).status_code == 200 and len(env.sent) == 1
    env.status = 403
    assert env.owner.post(_url(G, f"/{aid}/test")).status_code == 502
    monkeypatch.setenv("SOCIAL_ALERTS_ENABLED", "0")
    assert social_alerts.run_due(NOW)["checked"] == 0
    assert env.owner.get(_url(G)).get_json()["kill_switch"] is True
    assert env.owner.delete(_url(G, f"/{aid}")).status_code == 200
    assert env.owner.get(_url(G)).get_json()["alerts"] == []


def test_only_the_chosen_role_can_be_pinged(monkeypatch):
    monkeypatch.undo()
    got = {}

    class R:
        def raise_for_status(self): pass
        def json(self): return {}
    monkeypatch.setattr(discord_api.requests, "post", lambda url, headers, json, timeout: got.update(json) or R())
    discord_api.post_message(1, "t", "@everyone hi", ping_role=7)
    assert got["allowed_mentions"] == {"parse": [], "roles": ["7"]}
    discord_api.post_message(1, "t", "@everyone hi")
    assert got["allowed_mentions"] == {"parse": []}


def test_official_bot_runs_the_loop():
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    assert "self.social_alerts_loop.start()" in open(os.path.join(here, "bot.py"), encoding="utf-8").read()


def test_x_alerts_use_the_owners_key_else_the_platforms(monkeypatch):
    import social_alerts
    import twitter_verify
    from types import SimpleNamespace
    monkeypatch.setattr(twitter_verify, "_owner_key", lambda owner: "")
    monkeypatch.setattr(twitter_verify, "_platform_key", lambda: "PLATFORM")
    assert social_alerts.x_key(SimpleNamespace(owner_id=1)) == "PLATFORM"
    monkeypatch.setattr(twitter_verify, "_owner_key", lambda owner: "OWN")
    assert social_alerts.x_key(SimpleNamespace(owner_id=1)) == "OWN"
