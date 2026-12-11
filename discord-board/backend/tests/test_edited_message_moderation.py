"""An edit that adds banned content is moderated like a new message (both lineages:
the handler lives in CoreMixin). Uses real discord.py objects built from raw payloads."""
import asyncio
import os
import sys
import tempfile
from types import SimpleNamespace as NS

os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "ed.db"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import discord  # noqa: E402
import pytest  # noqa: E402

import bot_core  # noqa: E402
import moderation  # noqa: E402

GID, CID, UID, STAFF = 100, 200, 300, 301


def _member(uid, roles=()):
    return {"user": {"id": str(uid), "username": f"u{uid}", "discriminator": "0", "avatar": None},
            "roles": [str(r) for r in roles], "joined_at": "2026-01-01T00:00:00+00:00",
            "deaf": False, "mute": False, "flags": 0}


def _role(rid, perms):
    return {"id": str(rid), "name": f"r{rid}", "permissions": str(perms), "position": 0, "color": 0,
            "hoist": False, "managed": False, "mentionable": False, "flags": 0}


class Bot(bot_core.CoreMixin, discord.Client):
    custom_bot_id = None

    def __init__(self, cfg):
        super().__init__(intents=bot_core.build_intents())
        self.cfg, self.hits, self.ai = cfg, [], 0

    def _load_moderation(self, guild_id):
        return self.cfg

    async def _apply_decision(self, message, decision, cfg):
        self.hits.append((decision["category"], decision["detail"]))

    async def _smart_mod_check(self, message, cfg):
        self.ai += 1


@pytest.fixture()
def make(monkeypatch):
    moderation._event_log.clear()
    monkeypatch.setattr(bot_core, "serves", lambda bot, gid: True)

    def build(**over):
        import protection
        from models import ModerationSettings
        cfg = {"cf_enabled": True, "cf_action": "delete", "cf_nsfw": False, "cf_invites": True, "cf_links": True,
               "cf_custom_words": [], **protection._merged_extra(ModerationSettings(extra={})), **over}
        bot = Bot(cfg)
        guild = discord.Guild(state=bot._connection, data={
            "id": str(GID), "name": "G", "owner_id": "1",
            "roles": [_role(GID, 0), _role(9, 1 << 13)],
            "channels": [{"id": str(CID), "type": 0, "name": "c", "position": 0, "permission_overwrites": []}],
            "members": [_member(UID), _member(STAFF, [9])]})
        bot._connection._add_guild(guild)
        return bot
    return build


def _edit(text, uid=UID, edited="2026-12-11T00:00:00+00:00", cached=None, **over):
    data = {"id": "500", "channel_id": str(CID), "guild_id": str(GID), "content": text, "type": 0,
            "author": _member(uid)["user"], "edited_timestamp": edited, "timestamp": "2026-12-10T00:00:00+00:00",
            "attachments": [], "embeds": [], "mentions": [], "mention_roles": [], "mention_everyone": False,
            "pinned": False, "tts": False, "flags": 0, **over}
    p = discord.RawMessageUpdateEvent(data)
    p.cached_message = NS(content=cached) if cached is not None else None
    return p


def _run(bot, *payloads):
    async def go():
        for p in payloads:
            await bot.on_raw_message_edit(p)
    asyncio.run(go())
    return [c for c, _ in bot.hits]


def test_link_added_by_edit_is_caught_even_when_not_cached(make):
    bot = make()
    assert len(_run(bot, _edit("free money https://discord.gg/abcdef"))) == 1
    assert bot.hits[0][1].endswith("(edited message)")


def test_clean_edit_only_reaches_the_ai_layer(make):
    bot = make()
    assert _run(bot, _edit("hello")) == [] and bot.ai == 1


@pytest.mark.parametrize("payload", [
    _edit("https://discord.gg/abcdef", uid=STAFF),                                  # staff
    _edit("https://discord.gg/abcdef", edited=None),                                # link preview, not an edit
    _edit("https://discord.gg/abcdef", cached="https://discord.gg/abcdef"),              # text unchanged
    _edit("https://discord.gg/abcdef", webhook_id="1"),                             # webhook
    _edit("https://discord.gg/abcdef", author={**_member(5)["user"], "bot": True}),  # bot
    _edit("https://discord.gg/abcdef", uid=999),                                    # no longer a member
])
def test_not_moderated(make, payload):
    bot = make()
    assert _run(bot, payload) == [] and bot.ai == 0


def test_redelivered_edit_acts_once(make):
    assert len(_run(make(), _edit("https://discord.gg/abcdef"), _edit("https://discord.gg/abcdef"))) == 1


def test_kill_switch(make, monkeypatch):
    monkeypatch.setenv("EDIT_MODERATION_ENABLED", "0")
    assert _run(make(), _edit("https://discord.gg/abcdef")) == []


def test_partial_payload_never_raises(make):
    p = _edit("x")
    for k in ("author", "content"):
        p.data.pop(k)
    assert _run(make(), p) == []


def test_both_lineages_inherit_the_handler():
    from bot import GuildizerBot
    from custom_bot_manager import CustomBotClient
    for cls in (GuildizerBot, CustomBotClient):
        assert cls.on_raw_message_edit is bot_core.CoreMixin.on_raw_message_edit
