"""Giveaways (giveaways.py): start, enter, draw, announce, reroll, with the right bot."""
import asyncio
import os
import sys
import tempfile
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "gw.db"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402
import requests  # noqa: E402

import discord_api  # noqa: E402
import giveaways  # noqa: E402

OWNER, STRANGER = 8401, 8402
G, CUSTOM = 8501, 8502
LATER = datetime.utcnow() + timedelta(hours=2)


@pytest.fixture(scope="module")
def app():
    import app as appmod
    from database import SessionLocal, init_db
    from models import CustomBot, Guild, Member, User, UserGuild
    init_db()
    db = SessionLocal()
    db.add_all([User(id=u, username=f"u{u}") for u in (OWNER, STRANGER)])
    db.flush()
    db.add(CustomBot(id=85, owner_user_id=OWNER, application_id=2, bot_user_id=86, token_encrypted="x"))
    for gid in (G, CUSTOM):
        db.add(Guild(id=gid, name=f"S{gid}", owner_id=OWNER, bot_present=gid != CUSTOM, custom_bot_id=85 if gid == CUSTOM else None))
        db.flush()
        db.add(UserGuild(user_id=OWNER, guild_id=gid, is_owner=True, can_manage=True))
        db.add(Member(guild_id=gid, user_id=5, level=5))
    db.commit()
    db.close()
    SessionLocal.remove()
    return appmod.create_app()


@pytest.fixture(autouse=True)
def env(app, monkeypatch):
    import auth
    import social_alerts
    from config import Config
    from database import SessionLocal
    from models import Giveaway, GiveawayEntry, UserNotification
    db = SessionLocal()
    for m in (Giveaway, GiveawayEntry, UserNotification):
        db.query(m).delete()
    db.commit()
    db.close()
    SessionLocal.remove()
    monkeypatch.delenv("GIVEAWAYS_ENABLED", raising=False)
    e = NS(sent=[], edits=[], status=None, members={})

    def token(db, guild):
        return f"tok{guild.custom_bot_id or ''}"

    def post(cid, tok, text, components=None, **kw):
        if e.status:
            raise requests.HTTPError(response=NS(status_code=e.status))
        e.sent.append(NS(channel=cid, token=tok, text=text, components=components, **kw))
        return {"id": str(900 + len(e.sent))}
    monkeypatch.setattr(giveaways, "bot_token_for", token)
    monkeypatch.setattr(social_alerts, "bot_token_for", token)
    monkeypatch.setattr(discord_api, "post_message", post)
    monkeypatch.setattr(discord_api, "edit_message", lambda cid, mid, tok, body: e.edits.append(body))
    monkeypatch.setattr(discord_api, "get_guild_channels", lambda gid, token=None: [{"id": "5", "type": 0}])
    monkeypatch.setattr(discord_api, "get_member", lambda gid, uid, token=None: e.members.get(uid, {"roles": ["77"]}))

    def client(uid):
        c = app.test_client()
        c.set_cookie(Config.SESSION_COOKIE_NAME, auth._issue_session(uid))
        return c
    e.owner, e.stranger = client(OWNER), client(STRANGER)
    return e


def _url(gid, path=""):
    return f"/api/guilds/{gid}/giveaways{path}"


def _start(e, gid=G, **kw):
    r = e.owner.post(_url(gid), json={"prize": "Nitro *x*", "minutes": 60, "winner_count": 2, "channel_id": "5", **kw})
    assert r.status_code == 201, r.get_json()
    return r.get_json()["giveaway"]["id"]


def _row(e, gid=G):
    return e.owner.get(_url(gid)).get_json()["giveaways"][0]


def _enter(gw, *users, gid=G, roles=(77,)):
    return [giveaways.enter(gw, gid, u, f"u{u}", roles) for u in users]


@pytest.mark.parametrize("gid,token", [(G, "tok"), (CUSTOM, "tok85")])
def test_the_whole_thing_with_the_right_bot(env, gid, token):
    gw = _start(env, gid, role_id="77")
    first = env.sent[0]
    assert first.token == token and first.components[0]["components"][0]["custom_id"] == f"gz:gw:{gw}"
    assert "<@&77>" in first.embeds[0]["description"] and "Nitro \\*x\\*" in first.embeds[0]["title"]
    assert all(t.startswith("You're in!") for t in _enter(gw, 1, 2, 3, 4, gid=gid))
    assert _enter(gw, 1, gid=gid) == ["You're already in. Good luck!"]
    assert "role to enter" in _enter(gw, 8, gid=gid, roles=())[0]
    assert giveaways.run_due()["refreshed"] == 1 and "Entries: 4" in env.edits[-1]["embeds"][0]["description"]
    assert giveaways.run_due()["refreshed"] == 0
    env.members = {1: None, 2: {"roles": []}}                                # one left, one lost the role
    assert giveaways.run_due(LATER)["drawn"] == 1
    row = _row(env, gid)
    assert row["status"] == "ended" and {w["id"] for w in row["winners"]} == {"3", "4"} and row["entries"] == 4
    said = env.sent[1]
    assert set(said.ping_users) == {"3", "4"} and said.reply_to == 901 and said.token == token
    assert env.edits[-1]["components"] == []
    assert giveaways.run_due(LATER) == {"drawn": 0, "announced": 0, "refreshed": 0} and len(env.sent) == 2


def test_reroll(env):
    gw = _start(env, winner_count=1)
    _enter(gw, 1, 2)
    assert env.owner.post(_url(G, f"/{gw}/reroll"), json={"user_id": "1"}).status_code == 409
    assert env.owner.post(_url(G, f"/{gw}/end")).status_code == 200
    first = _row(env)["winners"][0]["id"]
    second = {"1": "2", "2": "1"}[first]
    assert env.owner.post(_url(G, f"/{gw}/reroll"), json={"user_id": first}).get_json() == {"ok": True, "warning": None}
    assert _row(env)["winners"][0]["id"] == second and env.sent[-1].ping_users == [second]
    r = env.owner.post(_url(G, f"/{gw}/reroll"), json={"user_id": second})
    assert r.status_code == 409 and r.get_json()["error"] == "nobody_left"


def test_level_limit_cancel_and_input(env):
    gw = _start(env, min_level=3)
    assert _enter(gw, 5)[0].startswith("You're in!") and "You're at level 1" in _enter(gw, 6)[0]
    body = {"prize": "x", "minutes": 60, "channel_id": "5"}
    assert env.owner.post(_url(G), json=body).status_code == 402
    assert env.owner.post(_url(CUSTOM, f"/{gw}/cancel")).status_code == 404       # another server's giveaway
    assert env.owner.post(_url(G, f"/{gw}/cancel")).status_code == 200
    assert env.owner.post(_url(G, f"/{gw}/end")).status_code == 409
    for bad in ({"prize": ""}, {"minutes": 1}, {"winner_count": 21}, {"channel_id": "6"}, {"role_id": "x"}):
        assert env.owner.post(_url(G), json={**body, **bad}).status_code == 400, bad
    env.status = 403
    assert env.owner.post(_url(G), json=body).status_code == 502
    assert len(env.owner.get(_url(G)).get_json()["giveaways"]) == 1                # nothing left behind


def test_failed_announcement_is_retried_then_reported_once(env):
    from database import SessionLocal
    from models import Giveaway, UserNotification
    gw = _start(env)
    _enter(gw, 1)
    env.status, now = 500, LATER
    for _ in range(9):
        giveaways.run_due(now)
        now += timedelta(hours=2)
    db = SessionLocal()
    assert db.get(Giveaway, gw).announce_tries == 5 and db.get(Giveaway, gw).winners[0]["id"] == "1"
    assert db.query(UserNotification).filter_by(user_id=OWNER).count() == 1
    SessionLocal.remove()


def test_kill_switch_access_and_my_data(env, monkeypatch):
    import privacy
    gw = _start(env)
    assert env.stranger.get(_url(G)).status_code == 403
    monkeypatch.setenv("GIVEAWAYS_ENABLED", "0")
    assert giveaways.run_due(LATER)["drawn"] == 0 and "paused" in _enter(gw, 1)[0]
    monkeypatch.delenv("GIVEAWAYS_ENABLED")
    _enter(gw, 1)
    assert privacy.delete_user_data(1)["giveaway_entries"] == 1
    giveaways.run_due(LATER)
    assert _row(env)["winners"] == [] and "no winner" in env.sent[-1].text


def test_the_button(env):
    gw, said = _start(env), []

    async def run():
        async def defer(**kw): said.append("defer")
        async def send(text, **kw): said.append(text)
        b = await giveaways.GiveawayButton.from_custom_id(None, None, {"gid": str(gw)})
        await b.callback(NS(response=NS(defer=defer), followup=NS(send=send), guild_id=G, user=NS(id=5, name="five", roles=[])))
    asyncio.run(run())
    assert said[0] == "defer" and said[1].startswith("You're in!")


def test_both_bots_have_the_button_and_the_official_one_the_loop():
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = {n: open(os.path.join(here, n), encoding="utf-8").read() for n in ("bot.py", "custom_bot_manager.py")}
    assert all("giveaways.GiveawayButton" in s for s in src.values()) and "self.giveaway_loop.start()" in src["bot.py"]
