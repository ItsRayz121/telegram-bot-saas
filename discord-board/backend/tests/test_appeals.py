"""Ban appeals (appeals.py): who may appeal, staff answers, the ban DM, both bot types."""
import asyncio
import os
import sys
import tempfile
from datetime import datetime, timedelta
from types import SimpleNamespace as NS
from urllib.parse import parse_qs, urlparse

os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "ap.db"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

import appeals  # noqa: E402
import discord_api  # noqa: E402

OWNER, STRANGER, BANNED = 8001, 8002, 8003
G, OFF, CUSTOM = 8101, 8102, 8103


@pytest.fixture(scope="module")
def app():
    import app as appmod
    from database import SessionLocal, init_db
    from models import CustomBot, Guild, ModerationSettings, User, UserGuild
    init_db()
    db = SessionLocal()
    db.add_all([User(id=u, username=f"u{u}") for u in (OWNER, STRANGER)])
    db.flush()
    db.add(CustomBot(id=81, owner_user_id=OWNER, application_id=2, bot_user_id=82, token_encrypted="x"))
    for gid, on in ((G, True), (OFF, False), (CUSTOM, True)):
        db.add(Guild(id=gid, name=f"S{gid}", owner_id=OWNER, bot_present=gid != CUSTOM,
                     custom_bot_id=81 if gid == CUSTOM else None))
        db.flush()
        db.add(ModerationSettings(guild_id=gid, extra={"appeals": {"enabled": on}}))
        db.add(UserGuild(user_id=OWNER, guild_id=gid, is_owner=True, can_manage=True))
    db.commit()
    db.close()
    SessionLocal.remove()
    return appmod.create_app()


@pytest.fixture(autouse=True)
def env(app, monkeypatch):
    import appeals_api
    import team_direct
    from database import SessionLocal
    from models import BanAppeal, ProtectionEvent, UserNotification
    db = SessionLocal()
    for m in (BanAppeal, ProtectionEvent, UserNotification):
        db.query(m).delete()
    db.commit()
    db.close()
    SessionLocal.remove()
    monkeypatch.delenv("BAN_APPEALS_ENABLED", raising=False)
    appeals._dms.clear()
    appeals_api._hits.clear()
    e = NS(bans={BANNED: "spam"}, calls=[], unban_error=None)

    def unban(gid, uid, reason=None, token=None):
        if e.unban_error:
            raise e.unban_error
        e.calls.append(("unban", gid, uid, token))
        e.bans.pop(uid, None)
    monkeypatch.setattr(team_direct, "bot_token_for", lambda db, gd: f"tok{gd.custom_bot_id or ''}")
    monkeypatch.setattr(discord_api, "get_ban", lambda gid, uid, token=None: {"reason": e.bans[uid]} if uid in e.bans else None)
    monkeypatch.setattr(discord_api, "unban_member", unban)
    monkeypatch.setattr(discord_api, "post_message", lambda cid, token, text, comp=None: e.calls.append(("post", cid, token)))
    monkeypatch.setattr(discord_api, "send_dm", lambda uid, token, text, comp=None: e.calls.append(("dm", uid, token, text, comp)))
    return e


def _staff(app, uid=OWNER):
    import auth
    from config import Config
    c = app.test_client()
    c.set_cookie(Config.SESSION_COOKIE_NAME, auth._issue_session(uid))
    return c


def _tok(gid=G, uid=BANNED):
    return appeals.make_token(uid, "sam", gid)


def _submit(app, gid=G, uid=BANNED, text="I am sorry, it was a mistake"):
    return app.test_client().post(f"/api/appeals/{gid}", json={"token": _tok(gid, uid), "text": text}).get_json()


@pytest.mark.parametrize("gid,token", [(G, "tok"), (CUSTOM, "tok81")])
def test_appeal_then_accept_lifts_the_ban_with_the_right_bot(app, env, gid, token):
    c = app.test_client()
    assert c.post(f"/api/appeals/{gid}/state", json={"token": _tok(gid)}).get_json()["state"] == "can"
    assert _submit(app, gid)["state"] == "open" and _submit(app, gid)["state"] == "open"
    staff = _staff(app)
    d = staff.get(f"/api/guilds/{gid}/appeals").get_json()
    assert len(d["open"]) == 1 and d["open"][0]["ban_reason"] == "spam" and d["link"].endswith(f"/appeal/{gid}")
    url = f"/api/guilds/{gid}/appeals/{d['open'][0]['id']}"
    assert staff.post(url, json={"decision": "accept", "reply": "ok"}).status_code == 200
    assert env.calls == [("unban", gid, BANNED, token)]
    assert staff.post(url, json={"decision": "decline"}).status_code == 409
    st = c.post(f"/api/appeals/{gid}/state", json={"token": _tok(gid)}).get_json()
    assert st["state"] == "accepted" and st["reply"] == "ok"
    env.bans[BANNED] = "again"                     # banned again later: may appeal again
    assert c.post(f"/api/appeals/{gid}/state", json={"token": _tok(gid)}).get_json()["state"] == "can"


def test_decline_makes_them_wait(app, env):
    from database import SessionLocal
    from models import BanAppeal
    _submit(app)
    staff = _staff(app)
    aid = staff.get(f"/api/guilds/{G}/appeals").get_json()["open"][0]["id"]
    assert staff.post(f"/api/guilds/{G}/appeals/{aid}", json={"decision": "decline", "reply": "No."}).status_code == 200
    st = _submit(app)
    assert st["state"] == "declined" and st["reply"] == "No." and st["until"] and env.calls == []
    assert "Staff wrote: No." in appeals.describe(st)
    db = SessionLocal()
    db.get(BanAppeal, aid).decided_at = datetime.utcnow() - timedelta(days=31)
    db.commit()
    SessionLocal.remove()
    assert _submit(app)["state"] == "open"


def test_failed_unban_leaves_the_appeal_open(app, env):
    _submit(app)
    staff = _staff(app)
    aid = staff.get(f"/api/guilds/{G}/appeals").get_json()["open"][0]["id"]
    env.unban_error = RuntimeError("down")
    assert staff.post(f"/api/guilds/{G}/appeals/{aid}", json={"decision": "accept"}).status_code == 502
    assert len(staff.get(f"/api/guilds/{G}/appeals").get_json()["open"]) == 1


def test_who_may_not_appeal(app, env, monkeypatch):
    c = app.test_client()
    assert _submit(app, uid=STRANGER)["state"] == "not_banned"
    assert _submit(app, text="hi")["state"] == "too_short"
    assert _submit(app, OFF)["state"] == "off" and c.get(f"/api/appeals/{OFF}").status_code == 404
    assert c.get(f"/api/appeals/{G}").get_json()["server"]["name"] == f"S{G}"
    for bad in (None, "x", 5, _tok(OFF)):            # no proof, or proof for another server
        assert c.post(f"/api/appeals/{G}", json={"token": bad, "text": "x" * 20}).status_code == 401
    monkeypatch.setenv("BAN_APPEALS_ENABLED", "0")
    assert _submit(app)["state"] == "off"


def test_staff_only(app, env):
    _submit(app)
    assert _staff(app, STRANGER).get(f"/api/guilds/{G}/appeals").status_code == 403
    assert _staff(app, STRANGER).post(f"/api/guilds/{G}/appeals/1", json={"decision": "accept"}).status_code == 403
    assert app.test_client().get(f"/api/guilds/{G}/appeals").status_code == 401


def test_lookups_are_rate_limited(app, env):
    c = app.test_client()
    codes = [c.post(f"/api/appeals/{G}/state", json={"token": _tok()}).status_code for _ in range(22)]
    assert codes[:20] == [200] * 20 and codes[-1] == 429


def test_sign_in_makes_no_account_or_session(app, env, monkeypatch):
    from config import Config
    from database import SessionLocal
    from models import User
    monkeypatch.setattr(Config, "DISCORD_CLIENT_ID", "1")
    monkeypatch.setattr(discord_api, "exchange_code", lambda code: {"access_token": "a"})
    monkeypatch.setattr(discord_api, "get_current_user", lambda t: {"id": str(BANNED), "username": "sam"})
    c = app.test_client()
    q = parse_qs(urlparse(c.get(f"/auth/discord/appeal/{G}").location).query)
    assert q["scope"] == ["identify"]
    r = c.get(f"/auth/discord/callback?code=x&state={q['state'][0]}")
    assert f"/appeal/{G}#t=" in r.location
    assert appeals.read_token(r.location.split("#t=")[1], G) == (BANNED, "sam")
    assert c.get_cookie(Config.SESSION_COOKIE_NAME) is None
    db = SessionLocal()
    assert db.get(User, BANNED) is None
    SessionLocal.remove()
    c.get(f"/auth/discord/appeal/{G}")
    assert "error=invalid_state" in c.get("/auth/discord/callback?code=x&state=wrong").location


def test_ban_dm_goes_out_only_when_wanted_and_is_capped(env):
    sent = []

    class M:
        bot, guild = False, NS(id=G, name="My *Server*")

        async def send(self, text, **kw):
            sent.append((text, kw["view"].children[0].item.custom_id))
    cfg = {"appeals": {"enabled": True, "dm_on_ban": True}}
    client = NS(custom_bot_id=None)

    async def go():
        await appeals.before_ban(client, M(), {"appeals": {"enabled": False}}, "x")
        await appeals.before_ban(client, M(), {"appeals": {"enabled": True, "dm_on_ban": False}}, "x")
        for _ in range(15):
            await appeals.before_ban(client, M(), cfg, "spam")
    asyncio.run(go())
    assert len(sent) == appeals.DM_PER_MINUTE
    assert sent[0][1] == f"gz:appeal:{G}" and "Reason: spam" in sent[0][0] and "\\*Server" in sent[0][0]


def test_a_dm_that_hangs_or_fails_never_stops_the_ban(env):
    class M:
        bot, guild = False, NS(id=G, name="S")

        async def send(self, *a, **kw):
            raise RuntimeError("closed")
    asyncio.run(appeals.before_ban(NS(custom_bot_id=1), M(), {"appeals": {"enabled": True}}, ""))


def test_dashboard_ban_sends_the_button_first(app, env, monkeypatch):
    monkeypatch.setattr(discord_api, "get_member", lambda *a: None)
    monkeypatch.setattr(discord_api, "ban_member", lambda gid, uid, r=None, token=None: env.calls.append(("ban", gid, uid, token)))
    r = _staff(app).post(f"/api/guilds/{CUSTOM}/moderation/action", json={"action": "ban", "user_id": "55", "reason": "bad"})
    assert r.status_code == 200, r.get_json()
    assert [c[0] for c in env.calls] == ["dm", "ban"] and env.calls[0][2] == env.calls[1][3] == "tok81"
    assert env.calls[0][4][0]["components"][0]["custom_id"] == f"gz:appeal:{CUSTOM}"


def test_button_and_modal(app, env):
    out = []

    class Resp:
        async def send_modal(self, m):
            out.append(("modal", m))

        async def send_message(self, text, **kw):
            out.append(("msg", text))

        async def defer(self, **kw):
            pass

    async def follow(text, **kw):
        out.append(("msg", text))

    class U:
        id = BANNED

        def __str__(self):
            return "sam"
    ix = NS(user=U(), response=Resp(), followup=NS(send=follow))

    async def go():
        await appeals.AppealButton(G).callback(ix)
        modal = out[-1][1]
        modal.box._value = "please let me back in"
        await modal.on_submit(ix)
        await appeals.AppealButton(G).callback(ix)
    asyncio.run(go())
    assert out[0][0] == "modal" and "was sent" in out[1][1] and "was sent" in out[2][1]


def test_both_bots_register_the_button():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for f in ("bot.py", "custom_bot_manager.py"):
        assert "appeals.AppealButton" in open(os.path.join(root, f), encoding="utf-8").read()


def test_settings_are_cleaned(app, env):
    r = _staff(app).put(f"/api/guilds/{G}/moderation", json={"appeals": {
        "enabled": 1, "question": "q" * 99, "wait_days": 9999, "junk": 1}}).get_json()["appeals"]
    assert r == {"enabled": True, "dm_on_ban": True, "question": "q" * 45, "wait_days": 365}


def test_approved_ban_uses_the_servers_own_bot(app, env, monkeypatch):
    from database import SessionLocal
    from models import ModApproval
    for name in ("ban_member", "kick_member", "timeout_member"):
        monkeypatch.setattr(discord_api, name, lambda *a, _n=name, **kw: env.calls.append((_n, kw.get("token") or a[-1])))
    db = SessionLocal()
    rows = [ModApproval(guild_id=CUSTOM, user_id=60 + i, kind=k, reason="r", status="pending") for i, k in enumerate(("kick", "ban", "timeout"))]
    db.add_all(rows)
    db.commit()
    ids = [r.id for r in rows]
    SessionLocal.remove()
    for i in ids:
        assert _staff(app).post(f"/api/guilds/{CUSTOM}/approvals/{i}/review", json={"decision": "approve"}).status_code == 200
    assert [c for c in env.calls if c[0] != "dm"] == [("kick_member", "tok81"), ("ban_member", "tok81"), ("timeout_member", "tok81")]
