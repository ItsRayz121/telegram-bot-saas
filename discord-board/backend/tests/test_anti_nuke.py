"""Anti-nuke on the live audit-log feed: real discord.py audit entries built from raw
gateway payloads, so classification is checked against what Discord actually sends."""
import asyncio
import os
import sys
import tempfile

os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "an.db"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import discord  # noqa: E402
import pytest  # noqa: E402

import anti_nuke as an  # noqa: E402

GID, OWNER, ME, EVIL, ROGUE = 100, 1, 2, 3, 4
ADMIN, MEMBERS, TOP, BOTROLE, MINE = 11, 12, 13, 14, 15
ADM = 1 << 3


def _role(rid, perms, pos, managed=False):
    return {"id": str(rid), "name": f"r{rid}", "permissions": str(perms), "position": pos, "color": 0,
            "hoist": False, "managed": managed, "mentionable": False, "flags": 0}


def _member(uid, roles, bot=False):
    return {"user": {"id": str(uid), "username": f"u{uid}", "discriminator": "0", "avatar": None, "bot": bot},
            "roles": [str(r) for r in roles], "joined_at": "2026-01-01T00:00:00+00:00",
            "deaf": False, "mute": False, "flags": 0}


@pytest.fixture()
def world(monkeypatch):
    an._events.clear(), an._tripped.clear()
    intents = discord.Intents.default()
    intents.members = True
    client = discord.Client(intents=intents)
    st = client._connection
    st.user = discord.ClientUser(state=st, data=_member(ME, [], True)["user"])
    guild = discord.Guild(state=st, data={
        "id": str(GID), "name": "G", "owner_id": str(OWNER), "channels": [],
        "roles": [_role(GID, 0, 0), _role(MEMBERS, 1 << 11, 1), _role(ADMIN, ADM, 2), _role(MINE, ADM, 3),
                  _role(TOP, ADM, 4), _role(BOTROLE, ADM, 2, managed=True)],
        "members": [_member(OWNER, []), _member(ME, [MINE], True), _member(EVIL, [ADMIN, MEMBERS]),
                    _member(ROGUE, [BOTROLE], True)]})
    st._add_guild(guild)
    cfg = {"enabled": True, "window_seconds": 300, "max_bans": 3, "max_kicks": 5, "max_channel_deletes": 3,
           "max_role_deletes": 3, "max_webhook_creates": 3, "max_channel_creates": 3, "max_role_creates": 3,
           "max_admin_grants": 1, "action": "strip_roles", "whitelist_user_ids": [], "alert_channel_id": None}
    log, removed = [], []
    monkeypatch.setattr(an, "_load_cfg", lambda gid: {"anti_nuke": cfg})
    monkeypatch.setattr(an, "_log_event", lambda g, action, uid, n, d: log.append((action, uid, d)))

    async def remove_roles(self, *roles, reason=None, atomic=True):
        removed.extend(r.id for r in roles)
    monkeypatch.setattr(discord.Member, "remove_roles", remove_roles)

    def send(action, user=EVIL, changes=(), options=None, n=1):
        async def go():
            for i in range(n):
                data = {"id": str(1000 + i), "user_id": str(user), "target_id": "50", "guild_id": str(GID),
                        "action_type": action, "changes": list(changes)}
                if options:
                    data["options"] = options
                got = []
                st.dispatch = lambda name, *a: got.append(a[0])
                st.parse_guild_audit_log_entry_create(data)
                await an.handle_entry(client, got[0])
        asyncio.run(go())
    return type("W", (), dict(send=staticmethod(send), cfg=cfg, log=log, removed=removed, guild=guild))


@pytest.mark.parametrize("action,label", [
    (22, "bans"), (12, "channel deletions"), (32, "role deletions"),
    (50, "webhook creation"), (10, "channel creation"), (30, "role creation")])
def test_threshold_trips_once_and_strips(world, action, label):
    world.send(action, n=2)
    assert world.log == []
    world.send(action, n=3)
    assert [(a, u) for a, u, _ in world.log] == [("stripped_roles", EVIL)] and label in world.log[0][2]
    assert world.removed == [ADMIN]                     # the plain member role stays


def test_prune_counts_every_removed_member(world):
    world.send(21, options={"delete_member_days": "1", "members_removed": "40"})
    assert world.log and "kicks" in world.log[0][2]


def _perm(old, new):
    c = {"key": "permissions", "new_value": str(new)}
    return [c if old is None else {**c, "old_value": str(old)}]


@pytest.mark.parametrize("action,changes,hit", [
    (31, _perm(0, ADM), True),                                           # role edited to Administrator
    (31, _perm(ADM, ADM | 1 << 11), False),                              # already admin, harmless addition
    (31, _perm(ADM, 0), False),                                          # admin taken away
    (31, [{"key": "name", "old_value": "a", "new_value": "b"}], False),   # rename
    (25, [{"key": "$add", "new_value": [{"id": str(ADMIN), "name": "x"}]}], True),
    (25, [{"key": "$add", "new_value": [{"id": str(MEMBERS), "name": "x"}]}], False),
    (25, [{"key": "$remove", "new_value": [{"id": str(ADMIN), "name": "x"}]}], False),
    (25, [{"key": "$add", "new_value": [{"id": "999", "name": "gone"}]}], False),
])
def test_admin_grants(world, action, changes, hit):
    world.send(action, changes=changes)
    assert bool(world.log) is hit


@pytest.mark.parametrize("who", [OWNER, ME, "listed"])
def test_exempt(world, who):
    if who == "listed":
        world.cfg["whitelist_user_ids"] = [str(EVIL)]
        who = EVIL
    world.send(22, user=who, n=10)
    assert world.log == []


def test_zero_means_not_watched_and_is_the_default_for_new_limits(world):
    import protection
    d = protection.EXTRA_DEFAULTS["anti_nuke"]
    assert {k for k in d if k.startswith("max_")} == set(an.KINDS.values())
    assert [d[k] for k in ("max_webhook_creates", "max_channel_creates", "max_role_creates",
                           "max_admin_grants")] == [0, 0, 0, 0]
    world.cfg["max_bans"] = 0
    world.send(22, n=50)
    assert world.log == []


def test_role_above_the_bot_does_not_stop_the_rest(world):
    world.guild.get_member(EVIL)._roles.add(TOP)
    world.send(22, n=3)
    assert world.removed == [ADMIN] and world.log[0][0] == "partly_stripped"


def test_rogue_bot_that_cannot_be_stripped_is_reported_as_not_contained(world):
    world.send(22, user=ROGUE, n=3)
    assert world.removed == [] and world.log[0][0] == "failed"


def test_uncached_admin_is_fetched(world, monkeypatch):
    evil = world.guild.get_member(EVIL)
    world.guild._remove_member(evil)

    async def fetch(self, uid):
        return evil
    monkeypatch.setattr(discord.Guild, "fetch_member", fetch)
    world.send(22, n=3)
    assert world.removed == [ADMIN] and world.log[0][0] == "stripped_roles"


def test_permission_is_requested_and_reported():
    import channel_access
    import discord_api
    assert discord_api._INVITE_BITS & (1 << 7)
    assert any(bit == 1 << 7 for bit, *_ in channel_access.GUILD_NEEDS)
