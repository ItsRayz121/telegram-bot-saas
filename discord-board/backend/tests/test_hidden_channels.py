"""Discord sends a placeholder for channels a bot can't view (live for all bots since
2026-11-16). It must never be stored as a channel, snapshotted, or restored."""
import asyncio
import os
import sys
import tempfile

os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "hc.db"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import discord  # noqa: E402
import pytest  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

import backups  # noqa: E402
import guild_sync  # noqa: E402

GID, ME, BOTROLE = 100, 2, 15
VIEW = 1 << 10


def _guild(bot_perms=VIEW | 1 << 4 | 1 << 28):
    client = discord.Client(intents=discord.Intents.default())
    st = client._connection
    user = {"id": str(ME), "username": "bot", "discriminator": "0", "avatar": None, "bot": True}
    st.user = discord.ClientUser(state=st, data=user)
    role = {"color": 0, "hoist": False, "managed": False, "mentionable": False, "flags": 0}

    def chan(cid, name, typ=0, ows=(), **kw):
        return {"id": str(cid), "type": typ, "name": name, "position": cid, "permission_overwrites": list(ows), **kw}
    deny_all = [{"id": str(GID), "type": 0, "allow": "0", "deny": str(VIEW)}]
    return discord.Guild(state=st, data={
        "id": str(GID), "name": "G", "owner_id": "1",
        "roles": [{"id": str(GID), "name": "@everyone", "permissions": str(VIEW), "position": 0, **role},
                  {"id": str(BOTROLE), "name": "Guildizer", "permissions": str(bot_perms), "position": 1, **role}],
        "channels": [chan(1, "general", topic="hi"), chan(2, "___hidden___", ows=deny_all, flags=1 << 17),
                     chan(3, "voice", 2, bitrate=64000, user_limit=0), chan(4, "___hidden___", 4, ows=deny_all, flags=1 << 17)],
        "members": [{"user": user, "roles": [str(BOTROLE)], "joined_at": "2026-01-01T00:00:00+00:00",
                     "deaf": False, "mute": False, "flags": 0}]})


def test_snapshot_leaves_hidden_channels_out_and_says_so():
    data = backups.snapshot_guild(_guild())
    assert [c["name"] for c in data["channels"]] == ["general", "voice"]
    assert data["hidden_channels"] == 2
    assert backups.hidden_note(2) == "2 private channels left out: the bot can't view them"
    assert backups.hidden_note(0) is None


def test_administrator_still_backs_up_everything():
    g = _guild(1 << 3)
    g.get_channel(2).name = "staff"
    assert "staff" in [c["name"] for c in backups.snapshot_guild(g)["channels"]]


@pytest.fixture()
def edits(monkeypatch):
    log = []

    def rec(kind):
        async def f(self, *a, **k):
            log.append((kind, self.id, k.get("name") or (a[0] if a and isinstance(a[0], str) else None)))
        return f
    monkeypatch.setattr(discord.TextChannel, "edit", rec("edit"))
    monkeypatch.setattr(discord.TextChannel, "set_permissions", rec("perm"))
    for m in ("create_text_channel", "create_category", "create_voice_channel"):
        monkeypatch.setattr(discord.Guild, m, rec("create"))
    return log


def _spec(cid, name, typ=0):
    return {"id": str(cid), "name": name, "type": typ, "parent_id": None, "topic": "", "nsfw": False, "slowmode": 0,
            "overwrites": [{"role_id": str(GID), "allow": "0", "deny": str(VIEW)}]}


def test_restore_ignores_placeholders_saved_by_older_snapshots(edits):
    # 1: now visible, but the old snapshot holds the placeholder. 9: deleted since.
    asyncio.run(backups._restore_channels(
        _guild(), {"channels": [_spec(1, "___hidden___"), _spec(9, "___hidden___"), _spec(8, "___hidden___", 4)]}, {}))
    assert edits == []


def test_restore_does_not_touch_a_channel_it_cannot_see_but_restores_the_rest(edits):
    asyncio.run(backups._restore_channels(
        _guild(), {"channels": [_spec(2, "staff"), _spec(1, "welcome"), _spec(7, "lost")]}, {}))
    assert {e[1] for e in edits if e[0] != "create"} == {1}
    assert ("edit", 1, "welcome") in edits
    assert [e for e in edits if e[0] == "create"] == [("create", GID, "lost")]


def test_sync_drops_placeholders_already_stored():
    from models import Base, Channel, Guild
    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng)
    db = sessionmaker(bind=eng)()
    db.add_all([Guild(id=GID, name="G"), Channel(id=2, guild_id=GID, name="___hidden___", type=0)])
    db.commit()
    guild_sync.sync_channels(db, _guild())
    db.commit()
    assert sorted(c.name for c in db.query(Channel).all()) == ["general", "voice"]
