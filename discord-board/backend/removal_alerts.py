"""Tell owners when a bot stops looking after their server.

Before this, an owner only found out by opening the dashboard. Now:

- The official bot is removed from a server (kicked, server deleted): the server's
  owner (and, if the owner never signed in, up to MAX_RECIPIENTS managers) gets a
  dashboard notification + web push, and one DM from the bot with a "Re-add" button.
  The server card shows a red "Bot removed" badge for REMOVED_BADGE_DAYS.
- A custom bot is removed from a server: its owner gets a dashboard notification.
- The bot loses a permission it needs (role edited, role taken away): a dashboard
  notification naming what stopped working, and at most one DM per PERM_DM_EVERY.

One attempt per event, never retried: a DM refused by Discord (DMs closed, no shared
server) is permanent. Custom-bot token failures already notify in custom_bot_manager.

Kill switch: GUILDIZER_REMOVAL_ALERTS_ENABLED=0 (no notifications or DMs; the
badge data is still recorded).
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta
from urllib.parse import urlencode

from config import Config
from models import Guild, UserGuild

log = logging.getLogger("guildizer.removal_alerts")

MAX_RECIPIENTS = 3
REMOVED_BADGE_DAYS = 30
PERM_DM_EVERY = timedelta(hours=6)

# Server-wide permissions worth an alert, with what stops working. Same list the
# dashboard's bot-access check uses (channel_access.GUILD_NEEDS), plus the basics.
ADMINISTRATOR = 1 << 3
_ESSENTIAL = (
    (1 << 10, "View Channels", "everything"),
    (1 << 11, "Send Messages", "replies, logs and announcements"),
)


def enabled() -> bool:
    return os.getenv("GUILDIZER_REMOVAL_ALERTS_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")


def readd_url(guild_id: int) -> str:
    """The one-click add link with this server preselected (auth.discord_add)."""
    base = Config.DISCORD_REDIRECT_URI.rsplit("/auth/", 1)[0]
    return f"{base}/auth/discord/add?{urlencode({'guild_id': str(guild_id)})}"


def servers_url() -> str:
    return f"{Config.FRONTEND_URL.rstrip('/')}{Config.GUILDIZER_FRONTEND_PATH}/servers"


def recipients(db, guild_id: int) -> list[int]:
    """Who hears about it: the server's owner(s) known to us; if none ever signed in,
    the first few people who can manage it."""
    owners = {uid for (uid,) in db.query(UserGuild.user_id)
              .filter(UserGuild.guild_id == guild_id, UserGuild.is_owner.is_(True)).all()}
    guild = db.get(Guild, guild_id)
    if guild is not None and guild.owner_id:
        owners.add(int(guild.owner_id))
    if owners:
        return sorted(owners)[:MAX_RECIPIENTS]
    managers = (db.query(UserGuild.user_id)
                .filter(UserGuild.guild_id == guild_id, UserGuild.can_manage.is_(True))
                .order_by(UserGuild.updated_at.desc()).limit(MAX_RECIPIENTS).all())
    return [uid for (uid,) in managers]


# --- removal -------------------------------------------------------------------
def record_removed(db, guild_id: int, name: str | None) -> list[int]:
    """Official bot left: stamp the guild and queue dashboard notifications.
    Returns the user ids to DM (empty when alerts are off). Caller commits."""
    guild = db.get(Guild, guild_id)
    if guild is not None:
        guild.perm_alert_missing = None
        if guild.custom_bot_id is not None:
            # The owner's own bot runs this server: the official bot leaving is expected
            # (often the owner kicked it after switching). No badge, no alert.
            return []
        guild.bot_removed_at = datetime.utcnow()
    if not enabled():
        return []
    import access
    label = name or (guild.name if guild is not None else None) or "a server"
    users = recipients(db, guild_id)
    for uid in users:
        access.notify(
            db, uid, f"Guildizer was removed from {label}"[:120],
            "Someone removed the bot or deleted the server, so moderation, XP and the rest "
            "stopped there. To bring it back, open Manage servers and press Re-add Guildizer.",
            "error")
    return users


def record_custom_removed(db, custom_bot, guild_id: int, name: str | None) -> None:
    """A customer's own bot left a server: tell the bot's owner. Caller commits."""
    if not enabled() or custom_bot is None:
        return
    import access
    label = name or "a server"
    access.notify(
        db, custom_bot.owner_user_id,
        f"@{custom_bot.bot_username or 'your bot'} was removed from {label}"[:120],
        "The server is back on the official Guildizer bot if it is still there. "
        "To use your own bot again, invite it from My Bots.",
        "warning")


def clear_removed(guild) -> None:
    """The bot is back: no badge."""
    guild.bot_removed_at = None


def removed_badge(guild) -> str | None:
    """ISO time for the red badge, only while the bot is still gone and it's recent."""
    at = getattr(guild, "bot_removed_at", None)
    if at is None or guild.is_served:
        return None
    if datetime.utcnow() - at > timedelta(days=REMOVED_BADGE_DAYS):
        return None
    return at.isoformat() + "Z"


def removed_embed_payload(guild_name: str, guild_id: int) -> dict:
    """Text + link for the DM (built here so it can be tested without discord.py)."""
    return {
        "title": f"Guildizer was removed from {guild_name}",
        "description": (
            "Moderation, XP, campaigns and the rest have stopped in that server. "
            "If that wasn't meant to happen, press **Re-add Guildizer**: your settings are kept."
        ),
        "url": readd_url(guild_id),
    }


async def dm_users(client, user_ids, title: str, description: str, url: str, label: str) -> int:
    """One DM per user with a link button. One try each; never raises. Returns how many sent."""
    if not user_ids or client is None or getattr(client, "custom_bot_id", None) is not None:
        return 0
    import discord
    sent = 0
    for uid in user_ids:
        try:
            user = client.get_user(int(uid)) or await client.fetch_user(int(uid))
            view = discord.ui.View(timeout=None)
            view.add_item(discord.ui.Button(label=label, url=url))
            await user.send(embed=discord.Embed(title=title[:256], description=description[:4000],
                                                colour=discord.Colour.red()), view=view)
            sent += 1
        except Exception:  # noqa: BLE001 - DMs closed / no shared server: permanent, don't retry
            log.info("Alert DM to %s not delivered", uid, exc_info=True)
    return sent


# --- lost permissions ------------------------------------------------------------
def missing_permissions(perm_value: int) -> list[dict]:
    """What the bot lacks server-wide, in the order a person should fix it."""
    if perm_value & ADMINISTRATOR:
        return []
    import channel_access
    needs = list(_ESSENTIAL) + list(channel_access.GUILD_NEEDS)
    return [{"name": n, "used_for": u} for bit, n, u in needs if not perm_value & bit]


def seed_permissions(db, guild_id: int, perm_value: int) -> None:
    """Record what's missing without alerting (bot just joined, or restarted), so the
    server card is right from the start and a later role edit only reports real losses.
    Caller commits."""
    guild = db.get(Guild, guild_id)
    if guild is not None:
        names = [m["name"] for m in missing_permissions(perm_value)]
        guild.perm_alert_missing = ",".join(names)[:300] or None


def record_permissions(db, guild_id: int, perm_value: int, now: datetime | None = None):
    """Compare with what was last alerted. Notifies only when something NEW is missing.
    Returns (user ids to DM, missing list); DMs are capped at one per PERM_DM_EVERY.
    Caller commits."""
    now = now or datetime.utcnow()
    guild = db.get(Guild, guild_id)
    if guild is None:
        return [], []
    missing = missing_permissions(perm_value)
    names = [m["name"] for m in missing]
    before = set(filter(None, (guild.perm_alert_missing or "").split(",")))
    guild.perm_alert_missing = ",".join(names)[:300] or None
    new = [m for m in missing if m["name"] not in before]
    if not new or not enabled():
        return [], missing
    import access
    label = guild.name or "your server"
    lines = "; ".join(f"{m['name']} ({m['used_for']})" for m in new)
    users = recipients(db, guild_id)
    for uid in users:
        access.notify(db, uid, f"Guildizer lost permissions in {label}"[:120],
                      f"Missing now: {lines}. Give them back in Server Settings > Roles > Guildizer.",
                      "warning")
    last = guild.perm_alert_dm_at
    if last is not None and now - last < PERM_DM_EVERY:
        return [], missing
    guild.perm_alert_dm_at = now
    return users, missing
