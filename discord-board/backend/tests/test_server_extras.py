"""Suggestions, birthdays, temporary roles and live counters, with the right bot per server."""
import asyncio
import inspect
import os
import sys
import tempfile
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "sx.db"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402
import requests  # noqa: E402

import birthdays  # noqa: E402
import counters  # noqa: E402
import discord_api  # noqa: E402
import social_alerts  # noqa: E402
import suggestions  # noqa: E402
import temp_roles  # noqa: E402

OWNER, STRANGER = 9401, 9402
G, CUSTOM = 9501, 9502
IDEA = "A weekly quiz night on Fridays"
BOTH = pytest.mark.parametrize("gid,token", [(G, "tok"), (CUSTOM, "tok95")])


@pytest.fixture(scope="module")
def app():
    import app as appmod
    from database import SessionLocal, init_db
    from models import CustomBot, Guild, User, UserGuild
    init_db()
    db = SessionLocal()
    db.add_all([User(id=u, username=f"u{u}") for u in (OWNER, STRANGER)])
    db.flush()
    db.add(CustomBot(id=95, owner_user_id=OWNER, application_id=2, bot_user_id=96, token_encrypted="x"))
    for gid in (G, CUSTOM):
        db.add(Guild(id=gid, name=f"S{gid}", owner_id=OWNER, bot_present=gid != CUSTOM, custom_bot_id=95 if gid == CUSTOM else None))
        db.flush()
        db.add(UserGuild(user_id=OWNER, guild_id=gid, is_owner=True, can_manage=True))
    db.commit()
    db.close()
    SessionLocal.remove()
    return appmod.create_app()


@pytest.fixture(autouse=True)
def env(app, monkeypatch):
    import auth
    from config import Config
    from database import SessionLocal
    from models import Birthday, GuildSettings, ServerCounter, Suggestion, SuggestionVote, TempRole, UserNotification
    db = SessionLocal()
    for m in (Birthday, GuildSettings, ServerCounter, Suggestion, SuggestionVote, TempRole, UserNotification):
        db.query(m).delete()
    db.commit()
    db.close()
    SessionLocal.remove()
    for k in ("SUGGESTIONS_ENABLED", "BIRTHDAYS_ENABLED", "TEMP_ROLES_ENABLED", "COUNTERS_ENABLED"):
        monkeypatch.delenv(k, raising=False)
    e = NS(sent=[], edits=[], status=None, members={}, roles=[], made=[], renamed=[], deleted=[], tokens=set(),
           counts={"approximate_member_count": 1204, "approximate_presence_count": 88, "premium_subscription_count": 3})

    def guard(tok):
        e.tokens.add(tok)
        if e.status:
            raise requests.HTTPError(response=NS(status_code=e.status))

    def post(cid, tok, text, components=None, **kw):
        guard(tok)
        e.sent.append(NS(channel=cid, token=tok, text=text, components=components, **kw))
        return {"id": str(900 + len(e.sent))}

    def made(gid, name, overwrites, token=None, reason=None):
        guard(token)
        e.made.append(NS(name=name, overwrites=overwrites, token=token))
        return {"id": str(700 + len(e.made))}
    for mod in (suggestions, birthdays, counters, temp_roles, social_alerts):
        monkeypatch.setattr(mod, "bot_token_for", lambda db, guild: f"tok{guild.custom_bot_id or ''}")
    fakes = {
        "post_message": post, "create_voice_channel": made,
        "edit_message": lambda cid, mid, tok, body: e.edits.append(body),
        "get_guild_channels": lambda gid, token=None: [{"id": "5", "type": 0}, {"id": "6", "type": 2}],
        "get_guild_roles": lambda gid, token=None: [{"id": "77", "name": "VIP", "permissions": "0"}, {"id": "78", "name": "Mod", "permissions": "4"}],
        "get_member": lambda gid, uid, token=None: e.members.get(uid, {"roles": []}),
        "get_guild_counts": lambda gid, token=None: (guard(token), e.counts)[1],
        "get_role_member_counts": lambda gid, token=None: (guard(token), {"77": 12})[1],
        "get_self_id": lambda token=None: 4242,
        "rename_channel": lambda cid, name, token=None: (guard(token), e.renamed.append(name)),
        "delete_channel": lambda cid, token=None, reason=None: (guard(token), e.deleted.append(cid)),
        "set_member_role": lambda gid, uid, rid, add, token=None, reason=None: (guard(token), e.roles.append((uid, rid, add))),
    }
    for name, fn in fakes.items():
        monkeypatch.setattr(discord_api, name, fn)

    def client(uid):
        c = app.test_client()
        c.set_cookie(Config.SESSION_COOKIE_NAME, auth._issue_session(uid))
        return c
    e.owner, e.stranger = client(OWNER), client(STRANGER)

    def call(method, path, gid=G, who=None, **body):
        r = getattr(who or e.owner, method)(f"/api/guilds/{gid}{path}", json=body or None)
        return r.status_code, r.get_json()
    e.call = call

    def query(model):
        db = SessionLocal()
        try:
            return db.query(model).order_by(model.id).all()
        finally:
            db.close()
            SessionLocal.remove()
    e.query = query
    return e


# ── Suggestions ──────────────────────────────────────────────────────────────

@BOTH
def test_suggest_vote_and_answer(env, gid, token):
    assert "doesn't take" in suggestions.submit(gid, 1, "sam", IDEA) and not env.sent      # off by default
    assert env.call("put", "/suggestions", gid, enabled=True)[0] == 400                    # needs a channel
    assert env.call("put", "/suggestions", gid, enabled=True, channel_id="6")[0] == 400    # a voice channel
    assert env.call("put", "/suggestions", gid, enabled=True, channel_id="5")[0] == 200
    assert suggestions.submit(gid, 1, "sam", IDEA + " *now*") == "Thanks! Your suggestion is in <#5>."
    msg = env.sent[0]
    sid = env.call("get", "/suggestions", gid)[1]["suggestions"][0]["id"]
    assert msg.token == token and "\\*now\\*" in msg.embeds[0]["description"] and msg.text == ""
    assert msg.components[0]["components"][1]["custom_id"] == f"gz:sg:{sid}:-1"
    for uid, value in ((1, 1), (2, 1), (3, -1), (3, 1), (1, 1)):
        body = suggestions.vote(sid, gid, uid, value)
    assert [b["label"] for b in body["components"][0]["components"]] == ["👍 2", "👎 0"]
    assert suggestions.vote(sid, 1, 9, 1) is None                                           # pressed from another server
    assert env.call("post", f"/suggestions/{sid}", CUSTOM if gid == G else G, decision="approve")[0] == 404
    assert env.call("post", f"/suggestions/{sid}", gid, decision="maybe")[0] == 400
    assert env.call("post", f"/suggestions/{sid}", gid, decision="approve", reply="In May")[0] == 200
    assert env.edits[0]["components"] == [] and "In May" in env.edits[0]["embeds"][0]["fields"][0]["value"]
    assert env.call("post", f"/suggestions/{sid}", gid, decision="decline")[0] == 409
    assert suggestions.vote(sid, gid, 9, 1)["components"] == []                              # closed: no new votes
    assert env.call("get", "/suggestions", gid)[1]["suggestions"][0]["up"] == 2


def test_suggestion_limits(env, monkeypatch):
    from models import Suggestion
    env.call("put", "/suggestions", enabled=True, channel_id="5")
    for bad in ("short", "join https://x.y now", "come to discord.gg/abc", "x" * 1001):
        suggestions.submit(G, 1, "sam", bad)
    env.status = 403
    assert "couldn't post" in suggestions.submit(G, 1, "sam", IDEA)
    env.status = None
    assert env.query(Suggestion) == []
    answers = [suggestions.submit(G, 1, "sam", IDEA) for _ in range(6)]
    assert len(env.query(Suggestion)) == 5 and "5 suggestions a day" in answers[-1]
    assert env.call("get", "/suggestions", who=env.stranger)[0] == 403
    monkeypatch.setenv("SUGGESTIONS_ENABLED", "0")
    assert "doesn't take" in suggestions.submit(G, 2, "x", IDEA)


def test_vote_button_redraws_the_message(env):
    env.call("put", "/suggestions", enabled=True, channel_id="5")
    suggestions.submit(G, 1, "sam", IDEA)
    sid = env.call("get", "/suggestions")[1]["suggestions"][0]["id"]
    seen = []

    async def noop(*a, **k):
        pass

    async def redraw(embed, view):
        seen.append([c.label for c in view.children])

    async def press():
        i = NS(response=NS(defer=noop), guild_id=G, user=NS(id=5), edit_original_response=redraw, followup=NS(send=noop))
        await suggestions.VoteButton(sid, 1).callback(i)
    asyncio.run(press())
    assert seen == [["👍 1", "👎 0"]]


# ── Birthdays ────────────────────────────────────────────────────────────────

@BOTH
def test_greets_once_and_lends_the_role(env, gid, token):
    from models import TempRole
    assert "doesn't celebrate" in birthdays.save(gid, 1, "sam", 14, 3)
    assert env.call("put", "/birthdays", gid, enabled=True)[0] == 400
    assert "staff permissions" in env.call("put", "/birthdays", gid, enabled=True, channel_id="5", role_id="78")[1]["message"]
    assert env.call("put", "/birthdays", gid, enabled=True, channel_id="5", role_id="77", hour=9, timezone="Asia/Karachi")[0] == 200
    assert birthdays.save(gid, 1, "sam", 31, 4) == "That date doesn't exist."
    for uid in (1, 2, 3):
        assert birthdays.save(gid, uid, f"u{uid}", 14, 3).startswith("Saved: 14 March")
    assert birthdays.save(gid, 1, "sam", None, None) == "Your birthday here is 14 March."
    env.members = {2: {"roles": ["77"]}, 3: None}                       # has it for good; left the server
    assert birthdays.run_due(datetime(2027, 3, 14, 3, 30)) == 0         # 08:30 in Karachi
    assert birthdays.run_due(datetime(2027, 3, 14, 4, 5)) == 2
    assert env.sent[0].token == token and "<@1>, <@2>" in env.sent[0].text and env.sent[0].ping_users == [1, 2]
    assert env.roles == [(1, 77, True)] and [r.user_id for r in env.query(TempRole)] == [1]
    assert birthdays.run_due(datetime(2027, 3, 14, 12, 0)) == 0
    assert temp_roles.run_due() == 0
    assert temp_roles.run_due(datetime.utcnow() + timedelta(hours=25)) == 1 and env.roles[-1] == (1, 77, False)
    assert env.call("get", "/birthdays", gid)[1]["total"] == 3
    assert "removed" in birthdays.save(gid, 1, "sam", None, None, remove=True)


def test_saving_it_on_the_day_is_not_a_free_greeting(env):
    env.call("put", "/birthdays", enabled=True, channel_id="5", hour=0)
    now = datetime.utcnow()
    birthdays.save(G, 1, "sam", now.day, now.month)
    birthdays.save(G, 1, "sam", None, None, remove=True)
    assert "from next year" in birthdays.save(G, 1, "sam", now.day, now.month)
    assert birthdays.run_due(now) == 0 and env.sent == []


def test_failed_greeting_stops_after_four_tries(env, monkeypatch):
    from models import Birthday, UserNotification
    env.call("put", "/birthdays", enabled=True, channel_id="5", hour=0, message="Hi")
    birthdays.save(G, 1, "sam", 14, 3)
    env.status = 500
    for minute in range(0, 60, 10):
        assert birthdays.run_due(datetime(2027, 3, 14, 5, minute)) == 0
    assert env.query(Birthday)[0].greeted_year == 2027 and len(env.query(UserNotification)) == 1
    env.status = None
    monkeypatch.setenv("BIRTHDAYS_ENABLED", "0")
    assert birthdays.run_due(datetime(2028, 3, 14, 5, 0)) == 0


# ── Temporary roles ──────────────────────────────────────────────────────────

class Role(NS):
    def __ge__(self, other):
        return self.pos >= other.pos


def _command(attach):
    """The plain function behind a slash command."""
    got = {}

    class Tree:
        def command(self, name, description):
            def deco(fn):
                got[name] = fn
                return fn
            return deco
    attach(NS(tree=Tree()))
    return next(iter(got.values()))


def _temprole(role, duration="7d", held=(), invoker_top=50, perms=True, fail=False):
    said, given = [], []

    async def send(text, **kw):
        said.append(text)

    async def defer(**kw):
        state.done = True

    async def add(r, reason=None):
        if fail:
            import discord
            raise discord.HTTPException(NS(status=403, reason="x"), "no")
        given.append(r.id)
    state = NS(done=False)
    p = NS(administrator=False, manage_roles=perms)
    i = NS(guild=NS(id=G, owner_id=OWNER, me=NS(top_role=Role(pos=40), guild_permissions=NS(manage_roles=True))),
           user=NS(id=3, top_role=Role(pos=invoker_top), guild_permissions=p), client=None,
           response=NS(is_done=lambda: state.done, send_message=send, defer=defer), followup=NS(send=send))
    member = NS(id=9, roles=list(held), add_roles=add, mention="<@9>")
    asyncio.run(_command(temp_roles.attach_command)(i, member, role, duration, "prize"))
    return said[-1], given


def test_temprole_gives_and_takes_back(env, monkeypatch):
    import mod_commands
    from models import TempRole

    async def quiet(*a, **k):
        pass
    monkeypatch.setattr(mod_commands, "_post_mod_log", quiet)
    vip = Role(id=77, pos=10, managed=False, mention="<@&77>", name="VIP")
    assert "Manage Roles" in _temprole(vip, perms=False)[0]
    assert "above mine" in _temprole(Role(id=79, pos=45, managed=False))[0]
    assert "below your own" in _temprole(vip, invoker_top=10)[0]
    assert "by hand" in _temprole(Role(id=79, pos=1, managed=True))[0]
    assert "duration" in _temprole(vip, duration="soon")[0]
    assert "permanently" in _temprole(vip, held=[vip])[0]
    assert "refused" in _temprole(vip, fail=True)[0] and env.query(TempRole) == []
    said, given = _temprole(vip)
    assert given == [77] and "until <t:" in said
    first = env.query(TempRole)[0].ends_at
    assert _temprole(vip, duration="9d", held=[vip])[1] == []            # a running one is extended
    rows = env.query(TempRole)
    assert len(rows) == 1 and rows[0].ends_at > first
    monkeypatch.setenv("TEMP_ROLES_ENABLED", "0")
    assert "paused" in _temprole(vip)[0]
    assert temp_roles.run_due(datetime.utcnow() + timedelta(days=10)) == 1     # still taken back with the switch off
    assert env.roles == [(9, 77, False)]


def test_taking_back_is_retried_then_reported(env):
    from database import SessionLocal
    from models import TempRole, UserNotification
    db = SessionLocal()
    temp_roles.remember(db, CUSTOM, 9, 77, 60, "x", "sam")
    temp_roles.remember(db, G, 8, 77, 60, "x", "gone")
    db.close()
    SessionLocal.remove()
    now = datetime.utcnow() + timedelta(minutes=2)
    env.status = 403
    for _ in range(8):
        temp_roles.run_due(now)
        now += timedelta(minutes=16)
    assert {r.status for r in env.query(TempRole)} == {"failed"} and env.tokens == {"tok", "tok95"}
    assert len(env.query(UserNotification)) >= 1 and env.query(TempRole)[0].attempts == 4


# ── Live counters ────────────────────────────────────────────────────────────

@BOTH
def test_counter_life(env, gid, token):
    code, d = env.call("post", "/counters", gid, kind="members")
    assert code == 201 and d["counter"]["value"] == 1204
    ch = env.made[0]
    assert ch.name == "Members: 1,204" and ch.token == token and ch.overwrites[0]["deny"] == str(1 << 20)
    assert env.call("post", "/counters", gid, kind="role", role_id="77", label=" Our   VIPs ")[1]["counter"]["label"] == "Our VIPs"
    assert env.call("post", "/counters", gid, kind="role", role_id="1")[0] == 400
    later = datetime.utcnow() + timedelta(minutes=11)
    assert counters.run_due(later) == 0 and env.renamed == []            # nothing changed
    env.counts["approximate_member_count"] = 1205
    assert counters.run_due(later + timedelta(minutes=5)) == 0           # not due yet
    assert counters.run_due(later + timedelta(minutes=11)) == 1 and env.renamed == ["Members: 1,205"]
    cid = d["counter"]["id"]
    assert env.call("delete", f"/counters/{cid}", CUSTOM if gid == G else G)[0] == 404
    env.status = 500
    assert env.call("delete", f"/counters/{cid}", gid)[0] == 502         # never forgets a channel that is still there
    env.status = None
    assert env.call("delete", f"/counters/{cid}", gid)[0] == 200 and env.deleted == [701]
    assert len(env.call("get", "/counters", gid)[1]["counters"]) == 1


def test_counter_limit_refusals_and_switch(env, monkeypatch):
    for _ in range(5):
        assert env.call("post", "/counters", kind="online")[0] == 201
    assert env.call("post", "/counters", kind="online")[0] == 409
    assert env.call("post", "/counters", CUSTOM, kind="nope")[0] == 400
    env.status = 403
    assert "Manage Channels" in env.call("post", "/counters", CUSTOM, kind="boosts")[1]["message"]
    env.status = None
    assert env.call("get", "/counters", CUSTOM)[1]["counters"] == []
    monkeypatch.setenv("COUNTERS_ENABLED", "0")
    assert env.call("post", "/counters", CUSTOM, kind="boosts")[0] == 503
    assert counters.run_due(datetime.utcnow() + timedelta(days=1)) == 0


def test_counter_stops_with_a_reason_and_can_be_retried(env, monkeypatch):
    from models import ServerCounter, UserNotification
    cid = env.call("post", "/counters", kind="members")[1]["counter"]["id"]
    now = datetime.utcnow()
    env.counts["approximate_member_count"] = 2
    env.status = 500
    for n in range(1, 9):
        counters.run_due(now + timedelta(minutes=11 * n))
    row = env.query(ServerCounter)[0]
    assert row.problem and row.tries == 4 and len(env.query(UserNotification)) == 1
    env.status = None
    assert env.call("post", f"/counters/{cid}/retry")[1]["counters"][0]["problem"] == "" and env.renamed == ["Members: 2"]

    def gone(*a, **k):
        raise requests.HTTPError(response=NS(status_code=404))
    monkeypatch.setattr(discord_api, "rename_channel", gone)             # staff deleted the channel in Discord
    env.counts["approximate_member_count"] = 3
    counters.run_due(now + timedelta(days=1))
    assert env.query(ServerCounter) == []


# ── Wiring ───────────────────────────────────────────────────────────────────

def test_wired_on_both_bots():
    import bot
    import bot_core
    import custom_bot_manager
    import privacy
    import settings_api
    for mod in (bot, custom_bot_manager):
        assert "suggestions.VoteButton" in inspect.getsource(mod)
    for loop in ("temp_role_loop", "birthday_loop", "counter_loop"):
        assert f"self.{loop}.start()" in inspect.getsource(bot)
    names = {c.name for c in bot.client.tree.get_commands()}
    assert {"temprole", "suggest", "birthday"} <= names <= settings_api._RESERVED | {c for c in names if " " in c or c[0].isupper()}
    assert bot_core.CoreMixin.birthday_loop.minutes == 10
    assert {"Birthday", "Suggestion", "SuggestionVote"} <= set(dir(privacy))
