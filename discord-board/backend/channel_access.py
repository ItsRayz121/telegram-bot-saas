"""What the bot can actually do in a server: per-channel access, its role position,
and server-wide permissions the owner may have unticked when adding it.

The permission maths follows Discord's documented order: @everyone role, then the
member's roles (Administrator or ownership short-circuits to everything), then on a
channel the @everyone overwrite, the member's role overwrites combined, and finally
the member's own overwrite. Without View Channel nothing else in a channel counts.

Pure functions take the raw REST objects (channels, roles, member), so they are tested
without Discord. `fetch_live` is the one place that calls Discord.
"""
from __future__ import annotations

import time

import discord_api

ADMINISTRATOR = 1 << 3
MANAGE_GUILD = 1 << 5
VIEW_CHANNEL = 1 << 10
SEND_MESSAGES = 1 << 11
EMBED_LINKS = 1 << 14
ATTACH_FILES = 1 << 15
READ_HISTORY = 1 << 16
ALL = (1 << 53) - 1

# What a log/alert channel needs from the bot, in the order a person fixes them.
POST_NEEDS = (
    (VIEW_CHANNEL, "View Channel"),
    (SEND_MESSAGES, "Send Messages"),
    (EMBED_LINKS, "Embed Links"),
    (READ_HISTORY, "Read Message History"),
)

# Server-wide permissions Guildizer's features rely on (the invite asks for all of them).
# An owner can untick any of them on Discord's add screen; these are the ones worth
# telling them about, with what stops working.
GUILD_NEEDS = (
    (1 << 28, "Manage Roles", "level roles, self-roles, verification"),
    (1 << 13, "Manage Messages", "deleting spam and scam messages"),
    (1 << 40, "Moderate Members", "timeouts"),
    (1 << 2, "Ban Members", "bans"),
    (1 << 1, "Kick Members", "kicks"),
    (1 << 4, "Manage Channels", "slow mode, lockdown, creating a private log channel"),
    (1 << 5, "Manage Server", "invite tracking, Discord AutoMod rules"),
    (1 << 7, "View Audit Log", "anti-nuke guard"),
)

_TEXT_TYPES = (0, 5)  # text, announcement


def _roles_by_id(roles):
    return {str(r["id"]): r for r in roles or []}


def base_permissions(guild_id, roles, member_role_ids, *, is_owner=False) -> int:
    if is_owner:
        return ALL
    by_id = _roles_by_id(roles)
    perms = int((by_id.get(str(guild_id)) or {}).get("permissions") or 0)
    for rid in member_role_ids or []:
        perms |= int((by_id.get(str(rid)) or {}).get("permissions") or 0)
    return ALL if perms & ADMINISTRATOR else perms


def channel_permissions(base: int, channel: dict, guild_id, member_id, member_role_ids) -> int:
    if base & ADMINISTRATOR or base == ALL:
        return ALL
    perms = base
    overwrites = channel.get("permission_overwrites") or []
    for ow in overwrites:                                   # 1. @everyone
        if str(ow.get("id")) == str(guild_id):
            perms = (perms & ~int(ow.get("deny") or 0)) | int(ow.get("allow") or 0)
    role_ids = {str(r) for r in member_role_ids or []}
    allow = deny = 0
    for ow in overwrites:                                   # 2. member's roles, combined
        if ow.get("type") == 0 and str(ow.get("id")) in role_ids:
            allow |= int(ow.get("allow") or 0)
            deny |= int(ow.get("deny") or 0)
    perms = (perms & ~deny) | allow
    for ow in overwrites:                                   # 3. the member itself
        if ow.get("type") == 1 and str(ow.get("id")) == str(member_id):
            perms = (perms & ~int(ow.get("deny") or 0)) | int(ow.get("allow") or 0)
    if not perms & VIEW_CHANNEL:
        return 0
    return perms


def missing_to_post(perms: int) -> list[str]:
    if not perms & VIEW_CHANNEL:
        return [name for _bit, name in POST_NEEDS]
    return [name for bit, name in POST_NEEDS if not perms & bit]


def everyone_can_view(channel: dict, guild_id, roles) -> bool:
    """Can a member with no roles read this channel? (public channel)"""
    base = base_permissions(guild_id, roles, [])
    return bool(channel_permissions(base, channel, guild_id, None, []) & VIEW_CHANNEL)


def top_position(roles, role_ids) -> int:
    by_id = _roles_by_id(roles)
    return max([int((by_id.get(str(r)) or {}).get("position") or 0) for r in role_ids or []] or [0])


def summarize(guild_id, channels, roles, member, bot_id, *, owner_id=None) -> dict:
    """Everything the dashboard shows about the bot's access in one server."""
    role_ids = [str(r) for r in (member or {}).get("roles") or []]
    base = base_permissions(guild_id, roles, role_ids, is_owner=str(owner_id) == str(bot_id))
    admin = base == ALL
    top = top_position(roles, role_ids)
    # Member roles the bot can't manage: higher than its own top role, so it can neither
    # moderate their holders nor hand them out as rewards. Staff roles (Administrator or
    # Manage Server) are meant to sit above bots and integration roles (other bots,
    # boosters) can't be assigned by anyone, so neither counts.
    staff = ADMINISTRATOR | MANAGE_GUILD
    above = sorted(
        (r for r in roles or [] if str(r["id"]) != str(guild_id) and not r.get("managed")
         and not int(r.get("permissions") or 0) & staff
         and int(r.get("position") or 0) > top),
        key=lambda r: -int(r.get("position") or 0))
    out_channels = {}
    for ch in channels or []:
        if ch.get("type") not in _TEXT_TYPES:
            continue
        perms = channel_permissions(base, ch, guild_id, bot_id, role_ids)
        out_channels[str(ch["id"])] = {"name": ch.get("name"), "missing": missing_to_post(perms)}
    return {
        "admin": admin,
        "missing_guild": [] if admin else [{"name": n, "used_for": u} for bit, n, u in GUILD_NEEDS if not base & bit],
        "roles_above": {"count": len(above), "names": [r.get("name") for r in above[:3]]},
        "channels": out_channels,
    }


# ── Live read ────────────────────────────────────────────────────────────────

_SELF_IDS: dict[str, tuple[int, float]] = {}
_SELF_TTL = 3600


def bot_id_for(token) -> int:
    """The bot's own user id, cached per token (it never changes for a token)."""
    key = token or "official"
    hit = _SELF_IDS.get(key)
    if hit and time.time() - hit[1] < _SELF_TTL:
        return hit[0]
    bid = discord_api.get_self_id(token)
    _SELF_IDS[key] = (bid, time.time())
    return bid


def fetch_live(guild_id: int, token, *, channels=None):
    """(channels, roles, bot member, bot id) straight from Discord. Raises on failure.
    Pass `channels` when the caller already fetched them."""
    bid = bot_id_for(token)
    if channels is None:
        channels = discord_api.get_guild_channels(guild_id, token=token)
    roles = discord_api.get_guild_roles(guild_id, token=token)
    member = discord_api.get_member(guild_id, bid, token)
    return channels, roles, member, bid
