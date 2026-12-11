"""Deleted / edited message log (official + custom bots).

With the `message_log` section on and a channel picked, a member's deleted or edited
message is posted to that channel: who, where, and the text before (and after) the change.

The text comes from discord.py's in-memory message cache and is never written to our
database. Discord doesn't send the text of a deleted message, so one that is too old for
the cache (or older than the last restart) is logged without it.

Posts are collected for FLUSH_SECONDS and sent as one message, so a purge or a raid can't
bury the channel: past MAX_PENDING the rest are only counted.

Kill switch: MESSAGE_LOG_ENABLED=0.
"""
from __future__ import annotations

import asyncio
import io
import logging
import os

import discord

import governor

log = logging.getLogger("guildizer.message_log")

FLUSH_SECONDS = 2.0
MAX_PENDING = 40
MAX_EMBEDS, MAX_CHARS = 10, 5500      # Discord allows 10 embeds and 6000 characters a message
TEXT_LIMIT = 900
DELETED, EDITED = 0xE74C3C, 0xF1C40F

_pending: dict[tuple, dict] = {}       # (bot, guild) -> {"embeds", "files", "skipped", "task"}


def enabled() -> bool:
    return os.getenv("MESSAGE_LOG_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")


def wants(cfg: dict | None, kind: str, channel) -> bool:
    """kind: 'log_deletes' | 'log_edits'."""
    ml = (cfg or {}).get("message_log") or {}
    if not (ml.get("enabled") and ml.get("channel_id") and ml.get(kind, True)):
        return False
    here = {str(channel.id), str(getattr(channel, "parent_id", None) or "")}
    own = {str(((cfg or {}).get(s) or {}).get("channel_id") or "")
           for s in ("message_log", "mod_log", "admin_alerts")} - {""}
    return not here & (own | {str(c) for c in ml.get("ignore_channel_ids") or []})


def _clip(text: str, limit: int = TEXT_LIMIT) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _base(title: str, color: int, message, channel, link: bool) -> discord.Embed:
    embed = discord.Embed(title=title, color=color, timestamp=discord.utils.utcnow())
    if message is not None:
        embed.set_author(name=str(message.author)[:200])
        embed.set_footer(text=f"User ID {message.author.id}")
    where = getattr(channel, "mention", f"#{channel}")
    if link and message is not None:
        where += f" · [Go to message]({message.jump_url})"
    embed.description = where
    return embed


def deleted_embed(message, channel) -> discord.Embed:
    """message is the cached copy, or None when Discord gave us only an ID."""
    embed = _base("Message deleted", DELETED, message, channel, link=False)
    if message is None:
        embed.description += "\nPosted too long ago to show who wrote it or what it said."
        return embed
    if message.content:
        embed.description += "\n\n" + _clip(message.content)
    files = ", ".join(a.filename for a in message.attachments)
    if files:
        embed.add_field(name="Files", value=_clip(files, 300), inline=False)
    if message.stickers:
        embed.add_field(name="Stickers", value=_clip(", ".join(s.name for s in message.stickers), 200), inline=False)
    return embed


def edited_embed(before_text: str | None, message, channel) -> discord.Embed:
    embed = _base("Message edited", EDITED, message, channel, link=True)
    embed.add_field(name="Before", inline=False,
                    value="Posted too long ago to show." if before_text is None else _clip(before_text) or "(no text)")
    embed.add_field(name="After", inline=False, value=_clip(message.content) or "(no text)")
    return embed


def bulk_embed(count: int, messages, channel):
    """(embed, transcript file or None) for a purge."""
    embed = _base(f"{count} messages deleted", DELETED, None, channel, link=False)
    if not messages:
        embed.description += "\nPosted too long ago to show what they said."
        return embed, None
    lines = []
    for m in sorted(messages, key=lambda m: m.id):
        files = "".join(f" [file: {a.filename}]" for a in m.attachments)
        lines.append(f"[{m.created_at:%Y-%m-%d %H:%M} UTC] {m.author} ({m.author.id}): {m.content}{files}")
    if len(messages) < count:
        embed.description += f"\nThe file has {len(messages)} of them. The others were posted too long ago."
    data = "\n".join(lines).encode("utf-8", "replace")[:1_000_000]
    return embed, discord.File(io.BytesIO(data), filename="deleted-messages.txt")


def queue(client, guild, channel_id, embed, file=None) -> None:
    """Add a post to the guild's next batch."""
    key = (client.custom_bot_id or 0, guild.id)
    box = _pending.get(key)
    if box is None:
        box = _pending[key] = {"embeds": [], "files": [], "skipped": 0}
        box["task"] = asyncio.create_task(_flush(key, guild, channel_id))
    if len(box["embeds"]) >= MAX_PENDING:
        box["skipped"] += 1
        return
    box["embeds"].append(embed)
    if file is not None and len(box["files"]) < 10:
        box["files"].append(file)


async def _flush(key, guild, channel_id) -> None:
    await asyncio.sleep(FLUSH_SECONDS)
    box = _pending.pop(key, None)
    channel = guild.get_channel(int(channel_id)) if box else None
    if channel is None or not hasattr(channel, "send"):
        return
    batches, size = [[]], 0
    for e in box["embeds"]:
        if batches[-1] and (len(batches[-1]) == MAX_EMBEDS or size + len(e) > MAX_CHARS):
            batches.append([])
            size = 0
        batches[-1].append(e)
        size += len(e)
    for i, batch in enumerate(batches):
        last = i == len(batches) - 1
        note = f"And {box['skipped']} more in the same moment, not shown." if last and box["skipped"] else None
        sent = await governor.safe(
            channel.send(content=note, embeds=batch, files=box["files"] if last else [],
                         allowed_mentions=discord.AllowedMentions.none()),
            what="message-log post")
        if not sent:
            return                     # no access or channel gone: don't hammer it
