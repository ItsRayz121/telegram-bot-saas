"""Deleted / edited message log (message_log.py), through the real CoreMixin handlers."""
import asyncio
from types import SimpleNamespace as NS

import discord
import pytest

import message_log
import moderation
import bot_core
from test_edited_message_moderation import CID, GID, STAFF, UID, _edit, make  # noqa: F401

LOG = 201


@pytest.fixture()
def bot(make, monkeypatch):  # noqa: F811
    monkeypatch.setattr(message_log, "FLUSH_SECONDS", 0.5)
    monkeypatch.delenv("MESSAGE_LOG_ENABLED", raising=False)
    message_log._pending.clear()
    b = make(message_log={"enabled": True, "channel_id": str(LOG), "log_deletes": True,
                          "log_edits": True, "ignore_channel_ids": []}, cf_enabled=False)
    guild = b.get_guild(GID)
    ch = discord.TextChannel(state=b._connection, guild=guild, data={
        "id": str(LOG), "type": 0, "name": "log", "position": 1, "permission_overwrites": []})
    b.sent = []

    async def send(self, **kw):
        assert self.id == LOG
        b.sent.append(kw)
    monkeypatch.setattr(discord.TextChannel, "send", send)
    guild._add_channel(ch)
    return b


def _msg(bot, text, mid=500, uid=UID, channel=CID, **over):
    return discord.Message(state=bot._connection, channel=bot.get_guild(GID).get_channel(channel),
                           data=_edit(text, uid=uid, edited=None, id=str(mid), **over).data)


def _delete(bot, cached=None, channel=CID, mid=500):
    p = discord.RawMessageDeleteEvent({"id": str(mid), "channel_id": str(channel), "guild_id": str(GID)})
    p.cached_message = cached
    return bot.on_raw_message_delete(p)


def _go(*coros):
    async def run():
        for c in coros:
            await c
        for box in list(message_log._pending.values()):
            await box["task"]
    asyncio.run(run())


def test_deleted_message_shows_who_where_and_what(bot):
    _go(_delete(bot, _msg(bot, "secret plan", uid=STAFF)))
    e = bot.sent[0]["embeds"][0]
    assert e.title == "Message deleted" and "secret plan" in e.description and f"<#{CID}>" in e.description
    assert str(STAFF) in e.footer.text and bot.sent[0]["allowed_mentions"].everyone is False


def test_uncached_delete_says_the_text_is_unknown(bot):
    _go(_delete(bot))
    assert "too long ago" in bot.sent[0]["embeds"][0].description


def test_edit_shows_before_and_after_even_for_staff(bot):
    _go(bot.on_raw_message_edit(_edit("after text", uid=STAFF, cached="before text")),
        bot.on_raw_message_edit(_edit("no cache", id="501")))
    assert [f.value for f in bot.sent[0]["embeds"][0].fields] == ["before text", "after text"]
    assert "too long ago" in bot.sent[0]["embeds"][1].fields[0].value


def test_not_logged(bot, monkeypatch):
    cfg = bot.cfg["message_log"]
    _go(_delete(bot, channel=LOG),                                                       # the log itself
        _delete(bot, _msg(bot, "x", author={"id": "5", "username": "b", "discriminator": "0",
                                             "avatar": None, "bot": True})),
        bot.on_raw_message_edit(_edit("x", edited=None)),                                # link preview
        bot.on_raw_message_edit(_edit("same", cached="same")))
    cfg["ignore_channel_ids"] = [str(CID)]
    _go(_delete(bot))
    cfg["ignore_channel_ids"] = []
    cfg["log_deletes"] = False
    _go(_delete(bot))
    cfg["log_deletes"] = True
    cfg["enabled"] = False
    _go(_delete(bot))
    cfg["enabled"] = True
    monkeypatch.setenv("MESSAGE_LOG_ENABLED", "0")
    _go(_delete(bot))
    monkeypatch.delenv("MESSAGE_LOG_ENABLED")
    monkeypatch.setattr(bot_core, "serves", lambda b, g: False)
    _go(_delete(bot))
    assert bot.sent == []


def test_purge_is_one_post_with_a_file(bot):
    p = discord.RawBulkMessageDeleteEvent({"ids": ["1", "2", "3"], "channel_id": str(CID), "guild_id": str(GID)})
    p.cached_messages = [_msg(bot, "second", 2), _msg(bot, "first", 1)]
    _go(bot.on_raw_bulk_message_delete(p))
    assert len(bot.sent) == 1
    text = bot.sent[0]["files"][0].fp.read().decode()
    assert text.index("first") < text.index("second")
    assert bot.sent[0]["embeds"][0].title == "3 messages deleted" and "2 of them" in bot.sent[0]["embeds"][0].description


def test_a_burst_is_batched_and_capped(bot):
    _go(*[_delete(bot, _msg(bot, "x" * 1900, 1000 + i), mid=1000 + i) for i in range(60)])
    shown = sum(len(s["embeds"]) for s in bot.sent)
    assert shown == message_log.MAX_PENDING and len(bot.sent) <= 10
    assert all(sum(len(e) for e in s["embeds"]) <= 6000 for s in bot.sent)
    assert "20 more" in bot.sent[-1]["content"]


def test_a_failing_log_never_stops_edit_moderation(bot, monkeypatch):
    bot.cfg["cf_enabled"] = True
    moderation._event_log.clear()
    monkeypatch.setattr(message_log, "edited_embed", lambda *a: 1 / 0)
    _go(bot.on_raw_message_edit(_edit("https://discord.gg/abcdef")))
    assert len(bot.hits) == 1
