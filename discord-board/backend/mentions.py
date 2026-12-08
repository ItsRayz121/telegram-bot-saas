"""Clickable mentions in what the bot posts.

Admins type `#general`, `@Moderators` or `/rank` in posts, welcome texts and
campaign descriptions. Discord only renders those as clickable when they are in
mention syntax: `<#channel_id>`, `<@&role_id>` and `</name:command_id>`. This
module converts names the server actually has; anything it can't resolve is
left exactly as typed, so a wrong guess never changes the text.

Slash-command ids come from Discord when the command tree syncs (or on first
use, via `remember_commands`). Kill switch: MENTION_LINKIFY_ENABLED=0.
"""
from __future__ import annotations

import os
import re

# `#name` / `@name` / `/name` at a word start; names are what Discord allows
# (letters, digits, - and _; roles may contain spaces, see _ROLE_RE).
_CHANNEL_RE = re.compile(r"(?<![\w<&/#])#([\w-]{1,100})")
_ROLE_RE = re.compile(r"(?<![\w<&/@])@([\w][\w -]{0,99})")
_COMMAND_RE = re.compile(r"(?<![\w<:/])/([a-z0-9_-]{1,32})\b")
_SKIP = re.compile(r"(`[^`]*`|https?://\S+|<[^>]+>)")   # code, links and existing mentions stay as they are

# {bot_key: {command_name: command_id}}; bot_key = custom bot id or 0 for the official bot.
_COMMAND_IDS: dict[int, dict[str, int]] = {}


def enabled() -> bool:
    return os.environ.get("MENTION_LINKIFY_ENABLED", "1").strip().lower() not in ("0", "false", "off", "no")


def remember_commands(bot_key: int, commands) -> None:
    """Store the ids of synced application commands (AppCommand objects or API dicts)."""
    ids = {}
    for c in commands or []:
        if isinstance(c, dict):       # raw API payload
            name, cid = c.get("name"), c.get("id")
        else:
            name, cid = getattr(c, "name", None), getattr(c, "id", None)
        if name and cid:
            ids[str(name)] = int(cid)
    if ids:
        _COMMAND_IDS[int(bot_key or 0)] = ids


def command(bot_key: int, name: str) -> str:
    """`</name:id>` when the id is known, else `/name` (still readable)."""
    cid = _COMMAND_IDS.get(int(bot_key or 0), {}).get(name)
    return f"</{name}:{cid}>" if cid else f"/{name}"


def channel(channel_id) -> str:
    return f"<#{int(channel_id)}>"


def role(role_id) -> str:
    return f"<@&{int(role_id)}>"


def linkify(text: str, guild=None, bot_key: int = 0, roles: bool = True) -> str:
    """Turn `#channel`, `@Role` and `/command` names into clickable mentions.

    roles=False for plain message text: a `<@&id>` there would really ping the
    role (every join/leave would ping @Moderators). Embeds never ping, so
    campaign cards and scheduled-post embeds keep roles=True.

    `guild` is a discord.Guild (or anything with .text_channels/.channels and
    .roles). Matching is case-insensitive on the exact name. @everyone/@here are
    never touched (they are not converted into role pings).
    """
    if not text or not enabled():
        return text
    link_roles = roles
    channels = {}
    roles = {}
    if guild is not None:
        for ch in list(getattr(guild, "channels", None) or getattr(guild, "text_channels", None) or []):
            name = getattr(ch, "name", None)
            if name and getattr(ch, "id", None):
                channels.setdefault(name.lower(), ch.id)
        for r in getattr(guild, "roles", None) or []:
            name = getattr(r, "name", None)
            if name and getattr(r, "id", None) and name not in ("@everyone", "@here"):
                roles.setdefault(name.lower(), r.id)
    commands = _COMMAND_IDS.get(int(bot_key or 0), {})

    def _ch(m):
        cid = channels.get(m.group(1).lower())
        return f"<#{cid}>" if cid else m.group(0)

    def _role(m):
        name = m.group(1)
        if name.split(" ")[0].lower() in ("everyone", "here"):
            return m.group(0)
        # Longest role name that the typed text starts with ("@Mods team" -> role "Mods team").
        for cand in sorted(roles, key=len, reverse=True):
            if name.lower().startswith(cand) and (len(name) == len(cand) or not name[len(cand)].isalnum()):
                return f"<@&{roles[cand]}>" + name[len(cand):]
        return m.group(0)

    def _cmd(m):
        cid = commands.get(m.group(1))
        return f"</{m.group(1)}:{cid}>" if cid else m.group(0)

    out = []
    for i, part in enumerate(_SKIP.split(text)):
        if i % 2 == 1:          # a protected span
            out.append(part)
            continue
        part = _CHANNEL_RE.sub(_ch, part)
        if roles and link_roles:
            part = _ROLE_RE.sub(_role, part)
        if commands:
            part = _COMMAND_RE.sub(_cmd, part)
        out.append(part)
    return "".join(out)
