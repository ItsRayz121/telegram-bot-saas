"""Welcome card in the bot's DMs.

Someone who opens a DM with the bot (or says hi / help / menu there) gets one
card that says which bot this is and where to go next:

- Official bot: an account-aware card (dm_support.py). Not linked: Sign up with
  Discord, Add to a server, Talk to support. Linked: My dashboard, Add to a server,
  My custom bot, Compare plans, My referral link, Talk to support.
- Custom (white-label) bot: says it is a custom bot and lists what it can do.
  It never links to Telegizer: a customer's bot must not point at us.

Shown at most once per person per bot every 12 hours unless asked for again.
Kill switch: DM_WELCOME_ENABLED=0.
"""
from __future__ import annotations

import os
import re
import time

import discord

from config import Config

_GREETING = re.compile(r"^\s*(hi|hello|hey|hiya|yo|start|help|menu|guildizer|/start)\s*[!.?]*\s*$", re.IGNORECASE)
_SEEN: dict[tuple[int, int], float] = {}
_REPEAT_AFTER = 12 * 3600
ACCENT = 0x5865F2


def enabled() -> bool:
    return os.environ.get("DM_WELCOME_ENABLED", "1").strip().lower() not in ("0", "false", "off", "no")


def should_show(bot_key: int, user_id: int, text: str, now: float | None = None) -> bool:
    """First DM from this person (in the last 12 h), or they asked: hi / help / menu."""
    if not enabled():
        return False
    now = time.monotonic() if now is None else now
    key = (int(bot_key or 0), int(user_id))
    asked = bool(_GREETING.match(text or ""))
    first = now - _SEEN.get(key, -_REPEAT_AFTER - 1) > _REPEAT_AFTER
    if asked or first:
        _SEEN[key] = now
        if len(_SEEN) > 50_000:       # bounded: drop the oldest half
            for k, _ in sorted(_SEEN.items(), key=lambda kv: kv[1])[:25_000]:
                _SEEN.pop(k, None)
        return True
    return False


def is_greeting(text: str) -> bool:
    return bool(_GREETING.match(text or ""))


def invite_url(application_id) -> str | None:
    if not application_id:
        return None
    from discord_api import bot_invite_permissions
    return ("https://discord.com/oauth2/authorize"
            f"?client_id={int(application_id)}&permissions={bot_invite_permissions(full=True)}"
            "&scope=bot%20applications.commands")


def official_card(application_id=None, status: dict | None = None):
    """The official bot's card, shaped by whether this Discord account is linked to a
    Telegizer account (dm_support.card). No status = treated as not linked."""
    import dm_support
    return dm_support.card(status or {"linked": False}, application_id)


def custom_card(bot_name: str, guild_names: list[str]) -> tuple[discord.Embed, None]:
    where = ", ".join(guild_names[:3]) + (f" and {len(guild_names) - 3} more" if len(guild_names) > 3 else "")
    embed = discord.Embed(
        title=bot_name or "Hello",
        description=(
            f"This is **{bot_name or 'this bot'}**, a custom bot"
            + (f" for **{where}**" if where else "")
            + ".\n\n"
            "**In the server you can use**\n"
            "`/rank` your level and XP · `/task` and `/remind` personal to-dos · "
            "`/note` quick notes\n\n"
            "Server settings are managed by its admins."
        ),
        colour=ACCENT,
    )
    return embed, None
