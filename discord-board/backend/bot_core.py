"""Shared bot engine for BOTH bot lineages (Phase 9).

The official Guildizer bot (bot.py) and every white-label custom bot
(custom_bot_manager.py) are thin clients over this module. All behavior lives
here, keyed by guild_id — ship a feature once and every bot has it on the next
deploy. (This is the same lineage rule Telegizer uses.)

Bot resolution: each guild is served by exactly ONE bot identity —
Guild.custom_bot_id NULL = the official bot, otherwise that custom bot. Event
handlers check serves() so two bots sharing a guild never double-moderate or
double-welcome. The routing map is cached in-process and refreshed every ~15s.
"""
from __future__ import annotations

import asyncio
import functools
import io
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone

import discord
from discord import app_commands
from discord.ext import tasks

import admin_alerts
import ai
import anti_nuke
import assistant
import automation_runtime
import bot_policy
import campaign_runtime
import raid_auto
import birthdays
import counters
import games
import night_mode
import spam_list
import giveaways
import quizzes
import suggestions
import temp_roles
import social_alerts
import campaign_views
import command_cleanup
import command_registrar
import digest_runtime
import dm_idle
import dm_support
import dm_welcome
import flood_guard
import mod_approvals
import campaign_roles
import escalation_learn
import role_apps
import staff_report
import role_policy
import slow_mode
import knowledge
import content_runtime
import governor
import appeals
import message_log
import mod_log
import guild_pulse
import guild_sync
import invite_tracking
import level_roles
import leveling
import mentions
import reply_split
import automod_sync
import auto_threads
import backups
import boosts
import mod_commands
import moderation
import moderation_runtime
import privacy
import privacy_command
import protection
import raid_guard
import report_review
import rank_card
import self_roles
import settings as settings_mod
import shared_bans
import social_replies
import starboard
import member_presence
import stats_runtime
import tickets
import verification
import voice_features
import work_pulse
from database import SessionLocal
from models import BotHealthEvent, CustomBot, Guild, GuildSettings, Member

log = logging.getLogger("guildizer.core")


def _avatar_key(user) -> str | None:
    """The user's own avatar hash (not a server-specific one), for the members list; None if unset."""
    try:
        av = getattr(user, "avatar", None)
        return str(av.key)[:64] if av is not None else None
    except Exception:  # noqa: BLE001 - never let a display detail break XP
        return None


def ladder_protected(guild, member) -> str | None:
    """Why the automatic warning ladder must not act on this member, else None. Mirrors the
    manual-command check (_check_target) and also exempts staff with Administrator."""
    if guild is None or member is None:
        return None
    if member.id == getattr(guild, "owner_id", None):
        return "server owner"
    perms = getattr(member, "guild_permissions", None)
    if perms is not None and perms.administrator:
        return "administrator"
    me = getattr(guild, "me", None)
    if me is not None and getattr(member, "top_role", None) is not None and member.top_role >= me.top_role:
        return "role at or above Guildizer's"
    return None


def _reward_role_ok(role) -> bool:
    """Level rewards are automatic, so they never grant a role carrying moderation or
    management permissions (same rule as self-roles). Kill switch:
    LEVEL_REWARD_SAFE_ONLY=0 restores the old unchecked behaviour."""
    if os.environ.get("LEVEL_REWARD_SAFE_ONLY", "1").strip().lower() in ("0", "false", "off", "no"):
        return True
    from self_roles import _role_is_safe
    return _role_is_safe(role)



# Auto-clean: Discord system-message types → the auto_clean config key that
# enables deleting them. Built with getattr so newer/older discord.py enum
# variants (boost tiers) degrade gracefully instead of raising at import.
def _system_clean_map() -> dict:
    out = {}
    pairs = [
        ("new_member", "join_messages"),
        ("premium_guild_subscription", "boost_messages"),
        ("premium_guild_subscription_tier_1", "boost_messages"),
        ("premium_guild_subscription_tier_2", "boost_messages"),
        ("premium_guild_subscription_tier_3", "boost_messages"),
        ("pins_add", "pin_notifications"),
    ]
    for enum_name, cfg_key in pairs:
        mt = getattr(discord.MessageType, enum_name, None)
        if mt is not None:
            out[mt] = cfg_key
    return out


_SYSTEM_CLEAN = _system_clean_map()


def _edit_moderation_enabled() -> bool:
    """Kill switch: EDIT_MODERATION_ENABLED=0 stops AutoMod from checking edited messages."""
    return os.getenv("EDIT_MODERATION_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")


# Both lineages need Server Members (join/leave) and Message Content (filter).
# Custom bots must have both toggled ON in their owner's Developer Portal —
# the connect wizard verifies this via the application flags before activation.
def build_intents() -> discord.Intents:
    intents = discord.Intents.default()
    intents.members = True
    intents.message_content = True
    return intents


# ── Bot resolution (guild -> serving bot identity) ─────────────────────────────
_ROUTING_TTL_SECONDS = 15
_routing_map: dict[int, int] = {}      # guild_id -> custom_bot_id (linked guilds only)
_routing_loaded_at: float = 0.0


def _load_routing() -> None:
    """Sync DB read — call off-loop via to_thread.

    Only links to RUNNING custom bots count: if a custom bot is disabled or in
    error (dead token), its guilds fall back to the official bot so the server
    keeps working. Both lineages run in one process and share this map, so the
    hand-off flips atomically for both identities — no double-handling window.
    """
    global _routing_map, _routing_loaded_at
    db = SessionLocal()
    try:
        rows = (
            db.query(Guild.id, Guild.custom_bot_id)
            .join(CustomBot, CustomBot.id == Guild.custom_bot_id)
            .filter(Guild.custom_bot_id.isnot(None), CustomBot.status == "active")
            .all()
        )
        _routing_map = {gid: cbid for gid, cbid in rows}
        _routing_loaded_at = time.monotonic()
    finally:
        db.close()
        SessionLocal.remove()


def refresh_routing_if_stale() -> None:
    """Sync; cheap no-op while fresh. Shared across all clients in the process."""
    if time.monotonic() - _routing_loaded_at > _ROUTING_TTL_SECONDS:
        try:
            _load_routing()
        except Exception:  # noqa: BLE001
            log.exception("Routing refresh failed; keeping previous map")


def _dashboard_url(guild_id: int) -> str:
    import onboarding
    return onboarding.dashboard_url(guild_id)


def serves(client, guild_id: int) -> bool:
    """True if `client` is the bot identity responsible for this guild."""
    linked = _routing_map.get(int(guild_id))
    if getattr(client, "custom_bot_id", None) is None:   # official bot
        return linked is None
    return linked == client.custom_bot_id


# ── AI-layer rate limits (Phase 16) ─────────────────────────────────────────────
_smartmod_last: dict[tuple[int, int], float] = {}   # (gid, uid) -> monotonic ts
_imageai_last: dict[int, float] = {}                # gid -> monotonic ts
_camp_role_backoff: dict = {}                       # (campaign_id, user_id) -> (retry-not-before, fails)
_escalation_last: dict[tuple, float] = {}           # (gid, uid) / (gid, uid, type)
_dm_last: dict[tuple[int, int], float] = {}
_ROLE_SYNC_PAGES = 20                               # pages of 100 members per server per tick
_role_sync_state: dict[int, dict] = {}              # gid -> level-role sweep progress
_emoji_react_last: dict[tuple[int, int], float] = {}     # sentiment reactions
_reaction_xp_last: dict[tuple[int, int], float] = {}     # reaction XP per author
_kb_reply_last: dict[tuple[int, int], float] = {}        # KB auto-replies
_imgunderstand_last: dict[tuple[int, int], float] = {}   # image understanding replies

# Caption keywords that make an image worth sending to the vision API (cost gating).
_HELP_KEYWORDS = (
    "?", "error", "help", "how", "why", "what", "fix", "issue", "problem",
    "wrong", "fail", "broke", "stuck", "doesn't", "cant", "can't", "explain",
)


def _has_help_keyword(text: str) -> bool:
    low = (text or "").lower()
    return any(k in low for k in _HELP_KEYWORDS)


# A "#channel-name" reference at a word boundary (e.g. "see #rules"). The
# lookbehind excludes a preceding "<" (real <#id> mentions) and any word char,
# so URL fragments like "example.com/page#section" are left untouched.
_CHANNEL_TOKEN = re.compile(r"(?<![\w<])#([A-Za-z0-9][\w-]{0,99})")


def linkify_channels(guild, text: str) -> str:
    """Turn plain "#channel-name" references in bot replies into clickable
    Discord <#channel_id> mentions, so AI/auto-reply answers link straight to the
    channel (e.g. "report it in #get-help"). Unmatched names are left as-is."""
    if not guild or not text or "#" not in text:
        return text
    by_name: dict[str, int] = {}
    for ch in (getattr(guild, "channels", None) or []):
        nm = getattr(ch, "name", None)
        if nm:
            by_name.setdefault(nm.lower(), ch.id)
    if not by_name:
        return text

    def _sub(m):
        cid = by_name.get(m.group(1).lower())
        return f"<#{cid}>" if cid else m.group(0)

    return _CHANNEL_TOKEN.sub(_sub, text)
_social_reply_last: dict[tuple[int, int], float] = {}    # social appreciation replies

_RATE_MAP_MAX_AGE = 3600  # entries older than this are dead weight


def _sweep_rate_maps() -> None:
    """Drop stale per-user rate-limit entries so the maps stay bounded."""
    cutoff = time.monotonic() - _RATE_MAP_MAX_AGE
    for m in (_smartmod_last, _imageai_last, _escalation_last, _dm_last,
              _emoji_react_last, _reaction_xp_last, _kb_reply_last, _social_reply_last):
        for key in [k for k, ts in m.items() if ts < cutoff]:
            m.pop(key, None)
    flood_guard.sweep(_RATE_MAP_MAX_AGE)
    slow_mode.sweep(_RATE_MAP_MAX_AGE)


# ── Emoji-reaction sentiment + text-command heuristics (dashboard parity) ───────
# Cheap keyword buckets — no AI cost; ordering = first matching bucket wins.
_SENTIMENT_BUCKETS = (
    ("😂", ("lol", "lmao", "rofl", "haha", "😂", "🤣")),
    ("🔥", ("fire", "hype", "let's go", "lets go", "lfg", "🔥", "insane", "crazy good")),
    ("🎉", ("congrat", "shipped", "released", "launched", "we won", "milestone", "🎉", "finally")),
    ("❤️", ("thank", "love", "appreciate", "awesome", "amazing", "great", "nice",
            "well done", "good job", "welcome", "glad")),
)

# Text-style command invocation: "!ban", "?rank", "$tip", ".kick", "/warn" as the
# first whitespace token. Slash commands sent through Discord's picker are
# interactions, not messages, so they never hit this.
_TEXT_CMD_RE = re.compile(r"^[!?$./][A-Za-z][\w-]{0,31}$")

_ESCALATION_LABELS = {
    "ai_kb": "AI knowledge base",
    "ai_image": "AI image review",
    "automation": "Automation error",
    "command": "Unknown command",
}


def _sentiment_emoji(text: str) -> str | None:
    low = (text or "").lower()
    if len(low) < 3:
        return None
    for emoji, needles in _SENTIMENT_BUCKETS:
        if any(n in low for n in needles):
            return emoji
    return None


# Discord caps crossposts at 10 per channel per hour; track a sliding window so
# a chatty announcement channel degrades to "first 10 publish" instead of 429s.
_publish_times: dict[int, list[float]] = {}


def _publish_budget_ok(channel_id: int) -> bool:
    now = time.monotonic()
    times = [t for t in _publish_times.get(channel_id, []) if now - t < 3600]
    if len(times) >= 10:
        _publish_times[channel_id] = times
        return False
    times.append(now)
    _publish_times[channel_id] = times
    if len(_publish_times) > 1000:
        _publish_times.clear()
    return True


def _build_scheduled_embed(cfg: dict, guild=None, bot_key: int = 0) -> discord.Embed:
    """Render a sanitized scheduler embed dict (content_api._clean_embed).

    The colour is the card's accent bar and image_url its banner. `#channel`,
    `@Role` and `/command` names in the text become clickable mentions."""
    try:
        color = int(str(cfg.get("color") or "#5865F2").lstrip("#"), 16)
    except ValueError:
        color = 0x5865F2
    embed = discord.Embed(
        title=cfg.get("title") or None,
        description=mentions.linkify(cfg.get("description") or "", guild, bot_key) or None,
        color=color,
    )
    if cfg.get("image_url"):
        embed.set_image(url=cfg["image_url"])
    if cfg.get("thumbnail_url"):
        embed.set_thumbnail(url=cfg["thumbnail_url"])
    if cfg.get("footer"):
        embed.set_footer(text=cfg["footer"])
    # The API guarantees at least one renderable field; a bad legacy dict just
    # fails the send, which governor.safe absorbs.
    return embed


def _link_buttons_view(buttons) -> discord.ui.View | None:
    """Link buttons under a scheduled card; None when there are none."""
    if not buttons:
        return None
    view = discord.ui.View(timeout=None)
    for btn in buttons[:5]:
        try:
            view.add_item(discord.ui.Button(label=str(btn["label"])[:80], url=btn["url"]))
        except Exception:  # noqa: BLE001 - a malformed legacy button is skipped
            continue
    return view if view.children else None

# ── Activity buffers (Phase 15) — flushed every ~60s by process_mod_actions ────
_activity_buffer: dict[tuple[int, int], list] = {}   # (gid, uid) -> [add_msgs, username]
_daily_msg_buffer: dict[int, int] = {}                # gid -> messages


def _note_activity(guild_id: int, user_id: int, username: str, counted_by_leveling: bool) -> None:
    _daily_msg_buffer[guild_id] = _daily_msg_buffer.get(guild_id, 0) + 1
    entry = _activity_buffer.setdefault((guild_id, user_id), [0, username])
    if not counted_by_leveling:
        entry[0] += 1
    entry[1] = username


def _forget_activity(user_id: int) -> None:
    """/privacy delete: drop this member's unwritten activity so the next flush
    can't recreate the rows we are about to delete."""
    for key in [k for k in _activity_buffer if k[1] == user_id]:
        _activity_buffer.pop(key, None)


# ── Data retention (append-only tables would otherwise grow forever) ───────────
_RETENTION = (
    ("feature_usage_events", 180),
    ("bot_health_events", 90),
    ("automation_executions", 90),
)
_last_prune_day: str | None = None


def prune_old_rows() -> None:
    """Sync — call off-loop. Runs the deletes at most once per UTC day."""
    global _last_prune_day
    today = datetime.utcnow().strftime("%Y-%m-%d")
    if _last_prune_day == today:
        return
    _last_prune_day = today
    from sqlalchemy import text as _text

    db = SessionLocal()
    try:
        for table, days in _RETENTION:
            cutoff = datetime.utcnow() - timedelta(days=days)
            db.execute(_text(f"DELETE FROM {table} WHERE created_at < :cutoff"),
                       {"cutoff": cutoff})
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
        log.exception("retention prune failed")
    finally:
        db.close()
        SessionLocal.remove()


# ── Health events (dashboard + admin fleet view) ───────────────────────────────
def record_health(custom_bot_id: int | None, event: str, detail: str | None = None) -> None:
    """Sync — call off-loop. Never raises."""
    db = SessionLocal()
    try:
        db.add(BotHealthEvent(custom_bot_id=custom_bot_id, event=event,
                              detail=(detail or "")[:300] or None))
        if custom_bot_id is not None and event == "connect":
            bot = db.get(CustomBot, custom_bot_id)
            if bot is not None:
                bot.last_online_at = datetime.utcnow()
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
        log.exception("record_health failed")
    finally:
        db.close()
        SessionLocal.remove()


def _record_heartbeat(custom_bot_id: int | None) -> None:
    """Sync — call off-loop. Never raises."""
    db = SessionLocal()
    try:
        guild_pulse.heartbeat(db, custom_bot_id)
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
        log.debug("heartbeat failed", exc_info=True)
    finally:
        db.close()
        SessionLocal.remove()


def _db_writable(custom_bot_id: int | None) -> bool:
    """Sync - call off-loop. True when the database accepts a write again."""
    db = SessionLocal()
    try:
        guild_pulse.heartbeat(db, custom_bot_id)
        db.commit()
        return True
    except Exception:  # noqa: BLE001
        db.rollback()
        return False
    finally:
        db.close()
        SessionLocal.remove()


_LOOP_RETRY_WAITS = (60, 300, 900, 3600)     # after 1, 2, 3, 4+ failed passes in a row


def _survives_errors(tick):
    """Keep a tasks.loop alive when one pass fails (discord.py ends the loop for good on an error,
    so one database hiccup used to stop scheduled messages until a restart).

    These loops send first and record it after, so repeating a failing pass every minute could send
    the same message every minute. After a failure the next pass waits (_LOOP_RETRY_WAITS) and
    runs only once the database accepts writes.
    """
    name = tick.__name__

    @functools.wraps(tick)
    async def safe(self) -> None:
        failed = self.__dict__.setdefault("_failed_loops", {})     # name -> (fails in a row, retry at)
        fails, retry_at = failed.get(name, (0, 0.0))
        if fails and (time.monotonic() < retry_at
                      or not await asyncio.to_thread(_db_writable, self.custom_bot_id)):
            return
        try:
            await tick(self)
            failed.pop(name, None)
        except Exception:  # noqa: BLE001
            wait = _LOOP_RETRY_WAITS[min(fails, len(_LOOP_RETRY_WAITS) - 1)]
            failed[name] = (fails + 1, time.monotonic() + wait - 5)      # -5: don't miss the tick at that minute
            log.exception("%s failed (%d in a row); next try in %d min", name, fails + 1, wait // 60)
    return safe


class GuildizerTree(app_commands.CommandTree):
    """Command tree that honours the per-command Status switch of the command table."""

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        name = getattr(interaction.command, "qualified_name", None)
        if interaction.guild_id is not None and name:
            if not await asyncio.to_thread(command_cleanup.command_enabled, interaction.guild_id, name):
                await interaction.response.send_message("This command is turned off on this server.", ephemeral=True)
                return False
            # "Who can run" = admins on a normally-open command: only server admins (Administrator or
            # Manage Server). Moderation commands check their own Discord permission in the command.
            if name not in command_cleanup.ADMIN_DEFAULT and await asyncio.to_thread(
                    command_cleanup.command_access, interaction.guild_id, name) == "admins":
                perms = getattr(interaction.user, "guild_permissions", None)
                if not (perms and (perms.administrator or perms.manage_guild)):
                    await interaction.response.send_message("Only server admins can use this command here.",
                                                            ephemeral=True)
                    return False
        return True


class CoreMixin:
    """Event handlers + DB helpers shared by GuildizerBot and CustomBotClient.

    Expects on the concrete class:
      custom_bot_id: int | None   (None = the official bot)
      tree: app_commands.CommandTree
      _booted: bool
    """

    custom_bot_id: int | None = None

    # --- one-time boot work (call from on_ready, guarded by _booted) ----------
    async def core_boot(self) -> None:
        guilds = list(self.guilds)
        ids = [gd.id for gd in guilds]
        await asyncio.to_thread(self._sync_all_guilds, guilds)
        await asyncio.to_thread(self._self_heal_settings, ids)
        if self.custom_bot_id is not None:
            # Auto-link: every guild this custom bot is in that isn't already
            # claimed by another custom bot is now served by it.
            await asyncio.to_thread(self._auto_link_guilds, ids)
        await asyncio.to_thread(_load_routing)
        served = [gid for gid in ids if serves(self, gid)]
        await asyncio.to_thread(self._seed_permissions, [gd for gd in guilds if serves(self, gd.id)])
        await command_registrar.register_all(self, served)
        for gd in guilds:
            if serves(self, gd.id):
                await invite_tracking.refresh_guild(gd)

    def _auto_link_guilds(self, guild_ids) -> None:
        db = SessionLocal()
        try:
            for gid in guild_ids:
                guild = db.get(Guild, gid)
                if guild is not None and guild.custom_bot_id is None:
                    guild.custom_bot_id = self.custom_bot_id
            db.commit()
        except Exception:  # noqa: BLE001
            db.rollback()
            log.exception("auto-link failed")
        finally:
            db.close()
            SessionLocal.remove()

    def _unlink_guild(self, guild_id) -> bool:
        """Returns True when the guild was still linked to this bot (an unexpected
        removal); False when the dashboard had already unlinked it (owner's choice)."""
        db = SessionLocal()
        try:
            guild = db.get(Guild, guild_id)
            was_linked = guild is not None and guild.custom_bot_id == self.custom_bot_id
            if was_linked:
                guild.custom_bot_id = None
            db.commit()
            return was_linked
        except Exception:  # noqa: BLE001
            db.rollback()
            log.exception("unlink failed for guild %s", guild_id)
            return False
        finally:
            db.close()
            SessionLocal.remove()

    # --- guild lifecycle -------------------------------------------------------
    async def on_guild_join(self, dguild: discord.Guild) -> None:
        log.info("[bot %s] joined guild %s (id=%s)",
                 self.custom_bot_id or "official", dguild.name, dguild.id)
        await asyncio.to_thread(self._sync_one_guild, dguild)
        await asyncio.to_thread(self._self_heal_settings, [dguild.id])
        if self.custom_bot_id is not None:
            await asyncio.to_thread(self._auto_link_guilds, [dguild.id])
        await asyncio.to_thread(_load_routing)
        if serves(self, dguild.id):
            await command_registrar.register_guild_commands(self, dguild.id)
            await asyncio.to_thread(self._seed_permissions, [dguild])
        # Last, after the sync: points whoever added the bot at the dashboard.
        # Official bot only; never raises.
        import onboarding
        await onboarding.send_welcome(self, dguild)

    async def on_guild_remove(self, dguild: discord.Guild) -> None:
        log.info("[bot %s] removed from guild %s (id=%s)",
                 self.custom_bot_id or "official", dguild.name, dguild.id)
        if self.custom_bot_id is not None:
            # Guild reverts to the official bot; don't flip bot_present (the
            # official bot may still be in it).
            if await asyncio.to_thread(self._unlink_guild, dguild.id):
                await asyncio.to_thread(self._alert_custom_removed, dguild.id, dguild.name)
            await asyncio.to_thread(_load_routing)
        else:
            to_dm = await asyncio.to_thread(self._mark_left, dguild.id, dguild.name)
            # One DM per owner with a Re-add button (removal_alerts.py). Never raises.
            import removal_alerts
            msg = removal_alerts.removed_embed_payload(dguild.name or "a server", dguild.id)
            await removal_alerts.dm_users(self, to_dm, msg["title"], msg["description"],
                                          msg["url"], "Re-add Guildizer")

    async def on_guild_role_update(self, before: discord.Role, after: discord.Role) -> None:
        # Only the bot's own roles matter here: a permission taken off them is a
        # feature that silently stops (removal_alerts.py).
        me = after.guild.me
        if me is None or after not in me.roles or before.permissions == after.permissions:
            return
        await self._check_own_permissions(after.guild)

    async def _check_own_permissions(self, guild) -> None:
        """Alert the owner once when the bot loses a server permission it needs."""
        if not serves(self, guild.id) or guild.me is None:
            return
        import removal_alerts
        value = int(guild.me.guild_permissions.value)
        try:
            to_dm, missing = await asyncio.to_thread(self._record_permissions, guild.id, value)
        except Exception:  # noqa: BLE001 - an alert must never break the event loop
            log.warning("permission check failed for guild %s", guild.id, exc_info=True)
            return
        if to_dm and missing:
            lines = "\n".join(f"- **{m['name']}**: {m['used_for']}" for m in missing)
            await removal_alerts.dm_users(
                self, to_dm, f"Guildizer lost permissions in {guild.name}",
                f"These stopped working:\n{lines}\n\nGive them back in Server Settings > Roles > Guildizer.",
                _dashboard_url(guild.id), "Open the dashboard")

    @staticmethod
    def _seed_permissions(guilds) -> None:
        """Store each served guild's missing permissions silently (removal_alerts)."""
        import removal_alerts
        db = SessionLocal()
        try:
            for gd in guilds:
                if gd.me is not None:
                    removal_alerts.seed_permissions(db, gd.id, int(gd.me.guild_permissions.value))
            db.commit()
        except Exception:  # noqa: BLE001 - display data only; never block boot or join
            db.rollback()
            log.warning("permission seed failed", exc_info=True)
        finally:
            db.close()
            SessionLocal.remove()

    @staticmethod
    def _record_permissions(guild_id, value):
        import removal_alerts
        db = SessionLocal()
        try:
            out = removal_alerts.record_permissions(db, guild_id, value)
            db.commit()
            return out
        except Exception:  # noqa: BLE001
            db.rollback()
            raise
        finally:
            db.close()
            SessionLocal.remove()

    def _alert_custom_removed(self, guild_id, name) -> None:
        import removal_alerts
        from models import CustomBot
        db = SessionLocal()
        try:
            removal_alerts.record_custom_removed(db, db.get(CustomBot, self.custom_bot_id), guild_id, name)
            db.commit()
        except Exception:  # noqa: BLE001
            db.rollback()
            log.warning("custom-bot removal alert failed for guild %s", guild_id, exc_info=True)
        finally:
            db.close()
            SessionLocal.remove()

    # --- moderation: message-level content filter + raid signals ---------------
    async def on_message(self, message: discord.Message) -> None:
        if message.guild is None:
            if not message.author.bot:
                await self._handle_dm(message)
            return
        # auto-clean: delete configured system messages (joins / boosts / pins)
        clean_key = _SYSTEM_CLEAN.get(message.type)
        if clean_key:
            if serves(self, message.guild.id):
                cfg = await asyncio.to_thread(self._load_moderation, message.guild.id)
                if cfg and (cfg.get("auto_clean") or {}).get(clean_key):
                    await governor.safe(message.delete(), what=f"auto-clean {clean_key}")
            return
        # Auto-publish announcement-channel posts to follower servers (Phase 4
        # native). Runs before the bot skip so our own scheduled posts publish too.
        if (getattr(message.channel, "type", None) == discord.ChannelType.news
                and message.type in (discord.MessageType.default, discord.MessageType.reply)
                and not message.flags.crossposted
                and serves(self, message.guild.id)):
            await self._maybe_auto_publish(message)
        # Thread auto-management (Phase 4 native): also before the bot skip so
        # bot posts can be threaded when include_bots is on. TTL-cached gate.
        if (isinstance(message.channel, discord.TextChannel)
                and message.type in (discord.MessageType.default, discord.MessageType.reply)
                and serves(self, message.guild.id)):
            await auto_threads.handle_message(self, message)
        if message.reference is not None and not message.author.bot and serves(self, message.guild.id):
            await self._maybe_learn_from_reply(message)
        if message.author.bot:
            return
        if not serves(self, message.guild.id):
            return
        # A re-delivered event for the same message must not moderate, award XP or
        # notify twice (in-process; the first delivery owns the decision).
        if not moderation.claim_message_event(
                message.guild.id, message.channel.id, message.id, message.edited_at):
            return

        # XP applies to everyone (including staff); moderation skips staff.
        counted = await self._maybe_award_xp(message)
        _note_activity(message.guild.id, message.author.id, str(message.author), counted)

        # Mini-games (games.py): short messages in a channel with a live game; cached otherwise.
        if message.content and len(message.content) <= 25 and games.maybe_live(message.channel.id):
            win = await asyncio.to_thread(games.answer, message.guild.id, message.channel.id, message.author.id,
                                          message.author.display_name, message.content)
            if win:
                try:
                    await message.reply(win, mention_author=False,
                                        allowed_mentions=discord.AllowedMentions.none())
                except discord.HTTPException:
                    pass

        # Staff skip moderation + AI layers, but content features (auto-responses,
        # mirrors, workflows) still run for them.
        perms = getattr(message.author, "guild_permissions", None)
        is_staff = bool(perms and (perms.administrator or perms.manage_guild
                                   or perms.manage_messages))

        cfg = await asyncio.to_thread(self._load_moderation, message.guild.id)
        report_review.remember(cfg, message)
        # First-message verification: challenge a non-staff member the first time
        # they speak (verify_on="first_message"). Deletes the message + gates them.
        vcfg = (cfg or {}).get("verification") or {}
        if (vcfg.get("enabled") and vcfg.get("verify_on") == "first_message"
                and not is_staff):
            if await self._maybe_first_message_verify(message, vcfg):
                return

        if is_staff or not cfg:
            if cfg:
                await self._maybe_emoji_react(message, cfg, is_staff=True)
            await self._maybe_auto_respond(message)
            await self._maybe_mirror(message)
            await self._run_workflows(
                "message_contains", message.guild,
                member=message.author, channel=message.channel,
                text=message.content or "",
            )
            return

        text = self._moderated_text(message)
        decision = self._content_decision(message, text, cfg)
        if decision is None:
            # Per-user flood guard (stateful) — runs even when the message itself
            # is clean, since flooding is about rate, not content.
            decision = flood_guard.check(message.guild.id, message.author.id, cfg)
        if decision is None:
            # Smart per-user slow mode (stateful) — a steady minimum gap between
            # one member's messages. Distinct from flood (bursts) and Discord's
            # native per-channel Slowmode. Baseline advances only on accepted
            # messages; the optional high-level exemption does its DB lookup only
            # on a would-be violation, keeping the common path DB-free.
            sd = None
            if not slow_mode.is_excluded(
                    cfg, message.channel.id,
                    [r.id for r in getattr(message.author, "roles", [])],
                    [(cfg.get("mod_log") or {}).get("channel_id"),
                     (cfg.get("message_log") or {}).get("channel_id"),
                     (cfg.get("admin_alerts") or {}).get("channel_id")]):
                sd = slow_mode.check(message.guild.id, message.author.id, cfg)
            if sd is not None:
                sc = (cfg.get("automod") or {}).get("slow_mode") or {}
                min_lvl = int(sc.get("exempt_min_level") or 0)
                if min_lvl > 0:
                    lvl = await asyncio.to_thread(
                        self._member_level, message.guild.id, message.author.id)
                    if lvl >= min_lvl:
                        slow_mode.accept(message.guild.id, message.author.id)
                        sd = None
                if sd and sd["action"] == "warn" and not sc.get("notify", True):
                    sd["action"] = "delete"  # silent removal
            decision = sd
        if decision is None:
            decision = self._smart_pattern_decision(message, text, cfg)
        if decision:
            await self._apply_decision(message, decision, cfg)
        else:
            if raid_guard.note_message(message.guild.id, message.author.id, text, cfg, name=str(message.author)):
                await self._raid_activated(message.guild, cfg)
            else:
                if await self._command_permissions_check(message, cfg):
                    return  # unauthorized command invocation deleted
                if await self._smart_mod_check(message, cfg):
                    return  # message acted on by the AI layer
                await self._image_ai_check(message, cfg)
                await self._escalation_check(message, cfg)
                await self._maybe_emoji_react(message, cfg, is_staff=False)
                await self._maybe_social_reply(message, cfg)
                responded = await self._maybe_auto_respond(message)
                if not responded:
                    responded = await self._image_understanding(message, cfg)
                if not responded:
                    await self._maybe_kb_reply(message, cfg)
                await self._maybe_mirror(message)
                await self._run_workflows(
                    "message_contains", message.guild,
                    member=message.author, channel=message.channel,
                    text=message.content or "",
                )

    @staticmethod
    def _moderated_text(message: discord.Message) -> str:
        """Message text plus embed titles/descriptions: what the content rules read."""
        text = message.content or ""
        for emb in message.embeds:
            text += " " + (emb.title or "") + " " + (emb.description or "")
        return text

    def _content_decision(self, message: discord.Message, text: str, cfg: dict) -> dict | None:
        """Rules that look only at what a message contains (no rates, no history)."""
        flags = self._media_flags(message)
        return (moderation.evaluate(text, cfg)
                or moderation.evaluate_automod(text, cfg)
                or moderation.evaluate_media(flags, cfg)
                or moderation.evaluate_content(text, flags, cfg))

    @staticmethod
    def _smart_pattern_decision(message: discord.Message, text: str, cfg: dict) -> dict | None:
        """Smart Moderation Layer 2 (rule-based); trusted members bypass it."""
        sm = (cfg.get("automod") or {}).get("smart_mod") or {}
        if moderation.is_trusted_user(message.author.id, sm.get("trusted_user_ids")):
            return None
        return moderation.evaluate_smart_patterns(text, cfg)

    async def _apply_decision(self, message: discord.Message, decision: dict, cfg: dict) -> None:
        """Act on a rule hit, then log, alert and feed the raid detector."""
        action_taken = await self._execute_action(message, decision, cfg)
        await asyncio.to_thread(
            self._log, message.guild.id, decision["category"], action_taken,
            message.author.id, str(message.author), message.channel.id, decision["detail"],
        )
        await mod_log.post(
            message.guild, cfg, action=action_taken, category=decision["category"],
            target_name=str(message.author), target_id=message.author.id,
            reason=decision["detail"], channel_name=f"#{message.channel}",
        )
        if action_taken == "ban":
            await admin_alerts.post(
                message.guild, cfg, "ban",
                f"Auto-banned **{message.author}** — {decision['detail']}",
            )
        await asyncio.to_thread(
            automation_runtime.dispatch_event, message.guild.id, "moderation_action",
            {"action": action_taken, "category": decision["category"],
             "user_id": str(message.author.id), "username": str(message.author),
             "detail": decision["detail"]},
        )
        if raid_guard.note_violation(message.guild.id, message.author.id, cfg, name=str(message.author),
                                     rule=decision["category"], text=message.content):
            await self._raid_activated(message.guild, cfg)

    # --- edited messages: the same content rules, nothing else -------------------
    async def on_raw_message_edit(self, payload: discord.RawMessageUpdateEvent) -> None:
        """A clean message can be edited into a scam link, so edits go through the
        content rules too. Raw event: it also fires for messages older than the cache.
        XP, auto-replies, mirrors, workflows and rate counters do not run on edits."""
        try:
            await self._log_edit(payload)
        except Exception:  # noqa: BLE001 - logging must never stop moderation
            log.exception("message log failed for guild %s", payload.guild_id)
        try:
            await self._moderate_edit(payload)
        except Exception:  # noqa: BLE001 - an edit must never break the event loop
            log.exception("edit moderation failed for guild %s", payload.guild_id)

    # --- deleted / edited message log (message_log.py) ----------------------------
    async def _message_log_cfg(self, guild_id, channel_id, kind):
        """(guild, channel, cfg) when this change should be logged, else None."""
        if guild_id is None or not message_log.enabled() or not serves(self, guild_id):
            return None
        guild = self.get_guild(guild_id)
        channel = guild.get_channel_or_thread(channel_id) if guild else None
        if channel is None:
            return None
        cfg = await asyncio.to_thread(self._load_moderation, guild_id)
        return (guild, channel, cfg) if message_log.wants(cfg, kind, channel) else None

    async def _log_edit(self, payload: discord.RawMessageUpdateEvent) -> None:
        data = payload.data
        if (not data.get("edited_timestamp") or data.get("webhook_id") or not data.get("author")
                or data["author"].get("bot", False)):
            return
        before = payload.cached_message.content if payload.cached_message is not None else None
        if before is not None and before == (data.get("content") or ""):
            return
        found = await self._message_log_cfg(payload.guild_id, payload.channel_id, "log_edits")
        if found:
            guild, channel, cfg = found
            message = discord.Message(state=self._connection, channel=channel, data=data)
            message_log.queue(self, guild, cfg["message_log"]["channel_id"],
                              message_log.edited_embed(before, message, channel))

    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent) -> None:
        cached = payload.cached_message
        if cached is not None and (cached.author.bot or cached.webhook_id):
            return
        try:
            found = await self._message_log_cfg(payload.guild_id, payload.channel_id, "log_deletes")
            if found:
                guild, channel, cfg = found
                message_log.queue(self, guild, cfg["message_log"]["channel_id"],
                                  message_log.deleted_embed(cached, channel))
        except Exception:  # noqa: BLE001
            log.exception("message log failed for guild %s", payload.guild_id)

    async def on_raw_bulk_message_delete(self, payload: discord.RawBulkMessageDeleteEvent) -> None:
        try:
            found = await self._message_log_cfg(payload.guild_id, payload.channel_id, "log_deletes")
            if found:
                guild, channel, cfg = found
                embed, file = message_log.bulk_embed(len(payload.message_ids), payload.cached_messages, channel)
                message_log.queue(self, guild, cfg["message_log"]["channel_id"], embed, file)
        except Exception:  # noqa: BLE001
            log.exception("message log failed for guild %s", payload.guild_id)

    async def _moderate_edit(self, payload: discord.RawMessageUpdateEvent) -> None:
        data = payload.data
        if (payload.guild_id is None or not _edit_moderation_enabled()
                or not data.get("edited_timestamp")      # link previews, pins: not a user edit
                or data.get("webhook_id") or (data.get("author") or {}).get("bot", False)
                or not data.get("author") or not serves(self, payload.guild_id)):
            return
        before = payload.cached_message
        if before is not None and before.content == (data.get("content") or ""):
            return
        guild = self.get_guild(payload.guild_id)
        channel = guild.get_channel_or_thread(payload.channel_id) if guild else None
        if channel is None:
            return
        cfg = await asyncio.to_thread(self._load_moderation, guild.id)
        if not cfg:
            return
        message = discord.Message(state=self._connection, channel=channel, data=data)
        if not isinstance(message.author, discord.Member):
            return                      # left the server, or roles unknown: never guess staff
        perms = message.author.guild_permissions
        if perms.administrator or perms.manage_guild or perms.manage_messages:
            return
        if not moderation.claim_message_event(guild.id, channel.id, message.id, message.edited_at):
            return
        text = self._moderated_text(message)
        decision = (self._content_decision(message, text, cfg)
                    or self._smart_pattern_decision(message, text, cfg))
        if decision:
            decision = {**decision, "detail": f"{decision['detail']} (edited message)"}
            await self._apply_decision(message, decision, cfg)
            return
        await self._smart_mod_check(message, cfg)

    async def _handle_dm(self, message: discord.Message) -> None:
        """Official bot: account-aware card, fixed answers, AI only in a support chat
        (dm_support.py). White-label bots: the DM assistant (Phase 17), AI replies
        grounded on the member's own tasks/reminders/notes, answering as themselves.

        A first DM (or hi / help / menu) gets the welcome card first; a bare
        greeting gets only the card."""
        if self.custom_bot_id is None:
            await self._handle_official_dm(message)
            return
        bot_key = self.custom_bot_id or 0
        if dm_welcome.should_show(bot_key, message.author.id, message.content or ""):
            name = self.user.name if self.user else ""
            embed, view = dm_welcome.custom_card(name, [g.name for g in self.guilds])
            kwargs = {"embed": embed}
            if view is not None:
                kwargs["view"] = view
            await governor.safe(message.channel.send(**kwargs), what="dm welcome")
            if dm_welcome.is_greeting(message.content or ""):
                return
        if not ai.is_configured():
            await governor.safe(message.channel.send(
                "Hi! I can track things for you in servers — try /remind, /note or /task "
                "there. DM chat needs the AI assistant, which isn't configured yet."
            ), what="dm fallback")
            return
        key = (self.custom_bot_id or 0, message.author.id)
        if time.monotonic() - _dm_last.get(key, 0.0) < 5:
            return
        if await asyncio.to_thread(privacy.is_opted_out, message.author.id):
            _dm_last[key] = time.monotonic()
            await governor.safe(message.channel.send(
                "You turned the AI assistant off with /privacy, so I won't read or answer "
                "DMs. Run /privacy in a server to turn it back on."
            ), what="dm opted out")
            return
        _dm_last[key] = time.monotonic()
        context = await asyncio.to_thread(self._personal_context, message.author.id)
        name = self.user.name if self.user else "Assistant"
        system = (
            f"You are {name}, a personal Discord assistant. Be brief, warm and useful. "
            "You can see the member's saved items below. You cannot take actions in DMs - "
            "tell them to use /task, /remind or /note in a server to add items.\n\n"
            + (f"MEMBER'S ITEMS:\n{context}" if context else "The member has no saved items yet.")
        )
        async with message.channel.typing():
            result = await asyncio.to_thread(ai.complete, system, message.content or "hi")
        if result is None or not result.text:
            await governor.safe(message.channel.send(
                "Sorry, I couldn't think of a reply just now - try again in a moment."
            ), what="dm error")
            return
        await asyncio.to_thread(self._log_ai, None, message.author.id, result)
        await governor.safe(message.channel.send(result.text[:1950]), what="dm reply")

    async def _handle_official_dm(self, message: discord.Message) -> None:
        """The official bot's DMs, with the quiet-chat clock (dm_idle.py) paused while a
        message is handled and restarted after it if a support chat is open."""
        uid = message.author.id
        dm_idle.stop(uid)
        chat_id = await asyncio.to_thread(dm_support.open_chat, uid)
        try:
            await self._answer_official_dm(message, chat_id)
        finally:
            if chat_id is not None:
                if await asyncio.to_thread(dm_support.chat_is_open, chat_id):
                    dm_idle.start(uid, message.channel, chat_id)
                else:                     # ended while the answer was being written
                    await dm_idle.hide_end(uid)

    async def _answer_official_dm(self, message: discord.Message, chat_id: int | None) -> None:
        """The official bot's DMs (dm_support.py). Order: an open support chat gets an AI
        reply; otherwise the card (first DM / hi / menu), then a fixed answer if the
        message matches one, else a short pointer with the card's buttons."""
        uid = message.author.id
        text = (message.content or "").strip()
        # Saved before the flood guard: a quick second line is kept (and the AI sees it
        # in the chat history on the next reply), it just doesn't get its own reply.
        await asyncio.to_thread(dm_support.record, uid, "in", "user", text or "[attachment]", chat_id)
        key = (0, uid)
        now = time.monotonic()
        if now - _dm_last.get(key, 0.0) < 2:      # flood guard: one reply per 2 s
            return
        _dm_last[key] = now
        status = await asyncio.to_thread(dm_support.account_status, uid)

        if chat_id is not None and text:
            if not dm_support.ai_enabled() or await asyncio.to_thread(privacy.is_opted_out, uid):
                await asyncio.to_thread(dm_support.end_chat, uid)
                reply = ("Live answers aren't available right now. Our team reads the contact page: "
                         f"{dm_support.contact_url()}")
                await governor.safe(message.channel.send(reply), what="dm support off")
                await dm_idle.hide_end(uid)
                await asyncio.to_thread(dm_support.record, uid, "out", "ai_off", reply, chat_id)
                return
            async with message.channel.typing():
                reply, source, result = await asyncio.to_thread(dm_support.ai_reply, uid, chat_id, text, status)
            tokens = (result.input_tokens, result.output_tokens) if result else None
            # Every reply in an open chat carries "End chat", on the newest message only.
            still_open = source != "limit"
            sent = await governor.safe(
                message.channel.send(reply[:1950], **({"view": dm_support.end_view()} if still_open else {})),
                what="dm support reply")
            if still_open and sent:
                await dm_idle.show_end(uid, message.channel, sent)
            elif not still_open:
                await dm_idle.hide_end(uid)
            await asyncio.to_thread(dm_support.record, uid, "out", source, reply, chat_id, tokens)
            if result is not None:
                await asyncio.to_thread(self._log_ai, None, uid, result)
            return

        showed_card = False
        if dm_welcome.should_show(0, uid, text):
            embed, view = dm_support.card(status, self.application_id)
            await governor.safe(message.channel.send(embed=embed, view=view), what="dm welcome")
            await asyncio.to_thread(dm_support.record, uid, "out", "menu", embed.description, chat_id)
            showed_card = True
            if not text or dm_support.is_greeting(text):
                return
        if dm_support.is_thanks(text):
            await governor.safe(message.channel.send(dm_support.THANKS_REPLY), what="dm thanks")
            await asyncio.to_thread(dm_support.record, uid, "out", "thanks", dm_support.THANKS_REPLY, chat_id)
            return
        hit = dm_support.match_faq(text)
        if hit is not None:
            faq_key, answer, link = hit
            await governor.safe(message.channel.send(answer, view=dm_support.answer_view(link)), what="dm faq")
            await asyncio.to_thread(dm_support.record, uid, "out", f"faq:{faq_key}", answer, chat_id)
            return
        if showed_card:
            return                      # the card already answers "what can you do"
        await governor.safe(message.channel.send(dm_support.FALLBACK,
                                                 view=dm_support.card_view(status, self.application_id)),
                            what="dm fallback")
        await asyncio.to_thread(dm_support.record, uid, "out", "fallback", dm_support.FALLBACK, chat_id)

    async def _official_dm_button(self, interaction: discord.Interaction, cid: str) -> None:
        """Talk to support / End chat / Referrals on the official bot's DM messages."""
        uid = interaction.user.id
        name = getattr(interaction.user, "name", "") or ""
        try:
            if cid == dm_support.SUPPORT_ID:
                # Acknowledge within Discord's 3 s window before any DB or HTTP work.
                await interaction.response.defer()
                status = await asyncio.to_thread(dm_support.account_status, uid, False)
                await asyncio.to_thread(dm_support.record, uid, "in", "button:support", "Talk to support")
                if not dm_support.ai_enabled() or await asyncio.to_thread(privacy.is_opted_out, uid):
                    reply = ("Our team answers through the contact page. Describe the problem there and "
                             f"include your Discord name: {dm_support.contact_url()}")
                    await interaction.followup.send(reply)
                    await asyncio.to_thread(dm_support.record, uid, "out", "support_contact", reply)
                    return
                chat_id = await asyncio.to_thread(dm_support.start_chat, uid, name, status.get("tg_id"))
                reply = ("You're talking to Guildizer support. Tell me what you need in one message and "
                         "I'll answer here. Our team can read this chat.")
                sent = await interaction.followup.send(reply, view=dm_support.end_view())
                channel = getattr(interaction, "channel", None)
                await dm_idle.show_end(uid, channel, sent)
                dm_idle.start(uid, channel, chat_id)
                await asyncio.to_thread(dm_support.record, uid, "out", "support_start", reply, chat_id)
            elif cid == dm_support.END_ID:
                dm_idle.stop(uid)
                # Acknowledges the click and takes the button off this message.
                await interaction.response.edit_message(view=None)
                await dm_idle.hide_end(uid)
                ended = await asyncio.to_thread(dm_support.end_chat, uid)
                reply = ("Chat ended. Message me any time, or type menu for the buttons."
                         if ended else "There's no open chat. Type menu for the buttons.")
                await interaction.followup.send(reply)
                await asyncio.to_thread(dm_support.record, uid, "out", "support_end", reply)
            elif cid == dm_support.REFERRALS_ID:
                await interaction.response.defer()
                await asyncio.to_thread(dm_support.record, uid, "in", "button:referrals", "Referrals")
                status = await asyncio.to_thread(dm_support.account_status, uid, False)
                acct = (await asyncio.to_thread(dm_support.fetch_account, status["tg_id"])
                        if status.get("linked") else None)
                if not status.get("linked"):
                    await interaction.followup.send(
                        "Sign up first and you'll get your own referral link.",
                        view=dm_support.card_view(status, self.application_id))
                    source = "referrals_signup"
                elif not acct or not acct.get("referral_link") or acct.get("referrals_enabled") is False:
                    await interaction.followup.send("Your referral link is on the referrals page.",
                                                    view=dm_support.referral_view())
                    source = "referrals_link"
                else:
                    await interaction.followup.send(embed=dm_support.referral_embed(acct),
                                                    view=dm_support.referral_view())
                    source = "referrals"
                await asyncio.to_thread(dm_support.record, uid, "out", source, None)
        except Exception:  # noqa: BLE001 - a stale or double click must never raise
            log.debug("dm button reply failed", exc_info=True)

    @staticmethod
    def _personal_context(user_id):
        db = SessionLocal()
        try:
            return assistant.personal_context(db, user_id)
        finally:
            db.close()
            SessionLocal.remove()

    @staticmethod
    def _add_task(user_id, guild_id, text):
        db = SessionLocal()
        try:
            t = assistant.add_task(db, user_id, guild_id, text)
            db.commit()
            return t.id
        finally:
            db.close()
            SessionLocal.remove()

    @staticmethod
    def _list_tasks(user_id):
        db = SessionLocal()
        try:
            return [(t.id, t.text) for t in assistant.list_tasks(db, user_id)]
        finally:
            db.close()
            SessionLocal.remove()

    @staticmethod
    def _complete_task(user_id, task_id):
        db = SessionLocal()
        try:
            ok = assistant.complete_task(db, user_id, task_id)
            db.commit()
            return ok
        finally:
            db.close()
            SessionLocal.remove()

    @staticmethod
    def _media_flags(message: discord.Message) -> dict:
        """Per-message media booleans the moderation matrix consumes. Photos /
        videos / GIFs are split out of raw attachments via content-type so the
        Extended Rules can block them individually."""
        photos = videos = gifs = False
        for a in message.attachments:
            ct = (a.content_type or "").lower()
            name = (a.filename or "").lower()
            if ct == "image/gif" or name.endswith((".gif", ".gifv")):
                gifs = True
            elif ct.startswith("image/"):
                photos = True
            elif ct.startswith("video/"):
                videos = True
        # Tenor/Giphy embeds count as GIFs even without an attachment.
        low = (message.content or "").lower()
        if "tenor.com" in low or "giphy.com" in low:
            gifs = True
        return {
            "attachments": bool(message.attachments),
            "stickers": bool(message.stickers),
            "voice": bool(getattr(message.flags, "voice", False)),
            "photos": photos, "videos": videos, "gifs": gifs,
            "mentions_bot": any(getattr(u, "bot", False) for u in message.mentions),
        }

    async def _smart_mod_check(self, message: discord.Message, cfg: dict) -> bool:
        """AI promo/spam layer (Smart Moderation Layer 3). Returns True when the
        message was acted on. Gated by ai_enabled (default on for legacy guilds).

        Prompt v2: only a confident ``promotional`` (or ``irrelevant``, when a
        topic is set) verdict removes anything. ``uncertain`` and ``unavailable``
        are logged and never act. ``ai_mode == "observe"`` logs what WOULD be
        removed without acting. The live config is re-read after the (slow) model
        call so a setting changed meanwhile is honoured."""
        sm = (cfg.get("automod") or {}).get("smart_mod") or {}
        if not sm.get("enabled") or not sm.get("ai_enabled", True) or not ai.is_configured():
            return False
        if moderation.is_trusted_user(message.author.id, sm.get("trusted_user_ids")):
            return False
        text = message.content or ""
        if len(text) < 20:   # too short to be meaningful promo
            return False
        key = (message.guild.id, message.author.id)
        limit = max(5, int(sm.get("ai_rate_limit_seconds", 30)))
        if time.monotonic() - _smartmod_last.get(key, 0.0) < limit:
            return False
        _smartmod_last[key] = time.monotonic()
        reply_text = None
        ref = message.reference.resolved if message.reference else None
        if isinstance(ref, discord.Message):
            reply_text = (ref.content or "").strip() or None
        outcome = await asyncio.to_thread(
            ai.classify_message, text, sm.get("group_topic") or "", reply_text, guild_id=message.guild.id)
        if outcome is None:
            return False          # no provider answered: nothing to record or act on
        verdict, reason, usage = outcome
        await asyncio.to_thread(self._log_ai, message.guild.id, message.author.id, usage)
        # "irrelevant" only means something when the owner set a topic.
        if verdict == "irrelevant" and not (sm.get("group_topic") or "").strip():
            verdict = "ok"
        removal = verdict in ("promotional", "irrelevant")

        # Re-read the live config: the model call took seconds.
        fresh_cfg = None
        try:
            fresh_cfg = await asyncio.to_thread(self._load_moderation, message.guild.id)
        except Exception:  # noqa: BLE001
            log.exception("smart_mod config re-read failed for guild %s", message.guild.id)
        fresh_sm = ((fresh_cfg or {}).get("automod") or {}).get("smart_mod") if fresh_cfg else None
        decision_state = moderation.revalidate_ai_decision(fresh_sm, message.author.id, verdict)
        if removal and decision_state == "apply":
            # The sender may have been promoted to staff while the model ran.
            member = message.guild.get_member(message.author.id) or message.author
            perms = getattr(member, "guild_permissions", None)
            if perms and (perms.administrator or perms.manage_guild or perms.manage_messages):
                decision_state = "skip:staff_since"

        if not removal or decision_state != "apply":
            # Non-action outcomes keep their own reason code in Protection Activity
            # (uncertain / unavailable / review-mode "would remove" / settings changed).
            if verdict == "ok" and decision_state != "observe":
                return False      # routine acceptable messages are not recorded
            code = {"ok": "acceptable"}.get(verdict, verdict)
            if removal:
                code = f"{verdict}:review" if decision_state == "observe" else f"{verdict}:{decision_state}"
            await asyncio.to_thread(
                self._log, message.guild.id, "smart_mod", "none", message.author.id,
                str(message.author), message.channel.id,
                f"[L3:{code}] no action - {reason or verdict}"[:255],
            )
            return False

        live = fresh_sm or sm
        action = live.get("action", "delete")
        decision = {"category": "smart_mod", "action": action, "matched": "ai",
                    "detail": f"AI flagged as {verdict}"}
        action_taken = await self._execute_action(message, decision, fresh_cfg or cfg)
        await asyncio.to_thread(
            self._log, message.guild.id, "smart_mod", action_taken,
            message.author.id, str(message.author), message.channel.id,
            f"[L3:ai_{verdict} v{moderation.AI_MOD_PROMPT_VERSION}] {reason or decision['detail']}"[:255],
        )
        return True

    async def _image_ai_check(self, message: discord.Message, cfg: dict) -> None:
        ia = (cfg.get("automod") or {}).get("image_ai") or {}
        if not ia.get("enabled") or not ai.is_configured() or not message.attachments:
            return
        limit = max(10, int(ia.get("rate_limit_seconds", 30)))
        if time.monotonic() - _imageai_last.get(message.guild.id, 0.0) < limit:
            return
        image = next((a for a in message.attachments
                      if (a.content_type or "").startswith("image/")), None)
        if image is None:
            return
        _imageai_last[message.guild.id] = time.monotonic()
        outcome = await asyncio.to_thread(ai.check_image, image.url)
        if outcome is None:
            return
        verdict, usage = outcome
        await asyncio.to_thread(self._log_ai, message.guild.id, message.author.id, usage)
        if verdict != "nsfw":
            # neither NSFW nor a clean OK = inconclusive — surface it if asked to
            first_word = (usage.text or "").strip().upper().strip(".,!\"'").split()[:1]
            if first_word != ["OK"]:
                await self._escalate_type(
                    message.guild, "ai_image",
                    f"Image review was inconclusive for a post by {message.author.mention} "
                    f"in {message.channel.mention} — {message.jump_url}",
                    user_id=message.author.id,
                )
            return
        decision = {"category": "image_nsfw", "action": ia.get("action", "delete"),
                    "matched": "image", "detail": "AI flagged image as NSFW"}
        action_taken = await self._execute_action(message, decision, cfg)
        await asyncio.to_thread(
            self._log, message.guild.id, "image_ai", action_taken,
            message.author.id, str(message.author), message.channel.id, decision["detail"],
        )

    async def _image_understanding(self, message: discord.Message, cfg: dict) -> bool:
        """Multimodal vision Q&A (Telegizer parity). When @mentioned (or replied
        to) with an image + caption, analyze the screenshot/error/chart and reply.
        Low-confidence answers escalate via the existing "ai_image" type. Smart
        cost gating keeps most images off the API. Returns True when replied."""
        iu = cfg.get("image_understanding") or {}
        if not iu.get("enabled") or not ai.is_configured() or not message.attachments:
            return False
        if await asyncio.to_thread(privacy.is_opted_out, message.author.id):
            return False
        image = next((a for a in message.attachments
                      if (a.content_type or "").startswith("image/")), None)
        if image is None:
            return False
        max_mb = int(iu.get("max_image_size_mb", 5) or 5)
        if (image.size or 0) > max_mb * 1024 * 1024:
            return False
        mentioned = bool(self.user and self.user in message.mentions)
        ref = message.reference.resolved if message.reference else None
        replied_to_me = bool(
            self.user and getattr(getattr(ref, "author", None), "id", None) == self.user.id
        )
        addressed = mentioned or replied_to_me
        caption = re.sub(r"<@!?\d+>", "", message.content or "").strip()

        # Cost gating: mention_only + cost_mode decide whether we hit the API.
        if iu.get("mention_only", True) and not addressed:
            return False
        if iu.get("require_caption", True) and not caption:
            return False
        cost_mode = iu.get("cost_mode", "balanced")
        if cost_mode == "aggressive_savings":
            if not addressed or not _has_help_keyword(caption):
                return False
        elif cost_mode == "balanced":
            if caption and "?" not in caption and not _has_help_keyword(caption):
                return False
        # "quality" analyzes any image that passed the mention/caption gates.

        key = (message.guild.id, message.author.id)
        if time.monotonic() - _imgunderstand_last.get(key, 0.0) < 30:
            return False
        _imgunderstand_last[key] = time.monotonic()

        outcome = await asyncio.to_thread(ai.understand_image, image.url, caption)
        if outcome is None:
            return False
        answer, confidence, usage = outcome
        await asyncio.to_thread(self._log_ai, message.guild.id, message.author.id, usage)
        threshold = float(iu.get("confidence_threshold", 0.65) or 0.65) * 100
        if confidence < threshold or not answer:
            if iu.get("escalate_low_confidence", True):
                await self._escalate_type(
                    message.guild, "ai_image",
                    f"Image understanding was low-confidence ({confidence}%) for "
                    f"{message.author.mention} in {message.channel.mention} — {message.jump_url}",
                    user_id=message.author.id,
                )
            return False
        await governor.safe(
            message.reply(answer[:1900], mention_author=False),
            what="image understanding reply",
        )
        await asyncio.to_thread(
            self._log, message.guild.id, "image_ai", "replied",
            message.author.id, str(message.author), message.channel.id,
            f"Answered an image question ({confidence}% confidence)",
        )
        return True

    async def _maybe_learn_from_reply(self, message: discord.Message) -> None:
        """Staff reply to one of our escalation alerts -> save question + answer to the KB."""
        ref = message.reference.resolved
        if not isinstance(ref, discord.Message) or ref.author.id != self.user.id                 or not (ref.content or "").startswith("🚨"):
            return                                     # cheap exit: not a reply to an escalation alert
        perms = getattr(message.author, "guild_permissions", None)
        if perms is None or not (perms.manage_messages or perms.administrator):
            return
        cfg = await asyncio.to_thread(self._load_moderation, message.guild.id)
        esc = (cfg or {}).get("escalation") or {}
        if not esc.get("learn_from_replies") or str(message.channel.id) != str(esc.get("alert_channel_id") or ""):
            return
        jump = escalation_learn.parse_jump(ref.content)
        if jump is None or jump[0] != message.guild.id:
            return
        channel = message.guild.get_channel(jump[1])
        if channel is None or not hasattr(channel, "fetch_message"):
            return
        try:
            original = await channel.fetch_message(jump[2])
        except discord.HTTPException:
            return
        entry = escalation_learn.qa_entry(original.content, message.content)
        if entry is None:
            return
        status = await asyncio.to_thread(escalation_learn.save, message.guild.id, *entry)
        note = {"saved": "📚 Saved to the knowledge base — Guildizer can answer this next time.",
                "duplicate": "📚 That question is already in the knowledge base.",
                "limit": "📚 The knowledge base is full for this plan, so this wasn't saved."}[status]
        await governor.safe(message.reply(note, mention_author=False), what="escalation learn ack")

    async def _escalation_check(self, message: discord.Message, cfg: dict) -> None:
        """Frustration keywords -> alert admins (heuristic, no AI cost)."""
        esc = cfg.get("escalation") or {}
        keywords = esc.get("keywords") or []
        if not esc.get("enabled") or not keywords:
            return
        low = (message.content or "").lower()
        hit = next((k for k in keywords if k and k in low), None)
        if hit is None:
            return
        key = (message.guild.id, message.author.id)
        if time.monotonic() - _escalation_last.get(key, 0.0) < 600:   # 10 min per member
            return
        _escalation_last[key] = time.monotonic()
        await asyncio.to_thread(
            self._log, message.guild.id, "escalation", "alerted",
            message.author.id, str(message.author), message.channel.id, f"keyword: {hit}",
        )
        ch_id = esc.get("alert_channel_id")
        channel = message.guild.get_channel(int(ch_id)) if ch_id else None
        if channel is not None and hasattr(channel, "send"):
            await governor.safe(channel.send(
                f"🚨 **Attention needed**: {message.author.mention} in {message.channel.mention} "
                f"mentioned \"{hit}\" — {message.jump_url}"
            ), what="escalation alert")

    async def _escalate_type(self, guild: discord.Guild, type_key: str, text: str,
                             *, user_id: int | None = None) -> None:
        """Per-type escalation (escalation.types): alert the configured channel.
        Independent of the keyword toggle — the checkbox itself is the opt-in.
        One alert per (member, type) per 10 minutes."""
        cfg = await asyncio.to_thread(self._load_moderation, guild.id)
        esc = (cfg or {}).get("escalation") or {}
        if type_key not in (esc.get("types") or []):
            return
        key = (guild.id, user_id or 0, type_key)
        if time.monotonic() - _escalation_last.get(key, 0.0) < 600:
            return
        _escalation_last[key] = time.monotonic()
        await asyncio.to_thread(
            self._log, guild.id, "escalation", type_key, user_id, None, None, text[:200],
        )
        ch_id = esc.get("alert_channel_id")
        channel = guild.get_channel(int(ch_id)) if ch_id else None
        if channel is not None and hasattr(channel, "send"):
            label = _ESCALATION_LABELS.get(type_key, type_key)
            await governor.safe(channel.send(f"🚨 **{label}**: {text}"[:1900]),
                                what="type escalation alert")

    async def _maybe_emoji_react(self, message: discord.Message, cfg: dict,
                                 *, is_staff: bool) -> None:
        """Dashboard-parity emoji reactions: 👍 on admin messages, sentiment
        reactions (with a per-member cooldown) on member messages."""
        er = cfg.get("emoji_reactions") or {}
        if not er.get("enabled"):
            return
        if is_staff:
            if er.get("admin_thumbs_up"):
                await governor.safe(message.add_reaction("👍"), what="admin thumbs-up")
            return
        if not er.get("sentiment_reactions"):
            return
        emoji = _sentiment_emoji(message.content or "")
        if emoji is None:
            return
        cooldown = max(1, int(er.get("cooldown_minutes") or 10)) * 60
        key = (message.guild.id, message.author.id)
        if time.monotonic() - _emoji_react_last.get(key, 0.0) < cooldown:
            return
        _emoji_react_last[key] = time.monotonic()
        await governor.safe(message.add_reaction(emoji), what="sentiment reaction")

    async def _maybe_social_reply(self, message: discord.Message, cfg: dict) -> None:
        """Human-like reply/reaction to appreciation messages ("thanks!"). Static
        pools, no AI cost; per-member cooldown so it stays warm, not spammy."""
        sr = cfg.get("social_replies") or {}
        if not sr.get("enabled"):
            return
        if not social_replies.is_appreciation(message.content or ""):
            return
        cooldown = max(1, int(sr.get("cooldown_minutes") or 5)) * 60
        key = (message.guild.id, message.author.id)
        if time.monotonic() - _social_reply_last.get(key, 0.0) < cooldown:
            return
        _social_reply_last[key] = time.monotonic()
        if sr.get("react_to_appreciation"):
            await governor.safe(message.add_reaction(social_replies.appreciation_emoji()),
                                what="appreciation reaction")
        if sr.get("reply_to_appreciation"):
            await governor.safe(
                message.reply(social_replies.pick_reply(sr.get("mode") or "friendly"),
                              mention_author=False),
                what="appreciation reply",
            )

    async def _command_permissions_check(self, message: discord.Message, cfg: dict) -> bool:
        """Text-style command misuse ("!ban", ".kick" … from non-staff). Deletes
        the message when command_permissions.delete_unauthorized is on; also
        feeds the 'command' escalation type. Returns True when deleted."""
        text = (message.content or "").strip()
        first = text.split()[0] if text else ""
        if not _TEXT_CMD_RE.match(first):
            return False
        deleted = False
        if (cfg.get("command_permissions") or {}).get("delete_unauthorized"):
            deleted = bool(await governor.safe(message.delete(),
                                               what="delete unauthorized command"))
            if deleted:
                await asyncio.to_thread(
                    self._log, message.guild.id, "command_permissions", "deleted",
                    message.author.id, str(message.author), message.channel.id,
                    f"unauthorized command {first}",
                )
        await self._escalate_type(
            message.guild, "command",
            f"{message.author.mention} used unrecognised command `{first}` "
            f"in {message.channel.mention}",
            user_id=message.author.id,
        )
        return deleted

    async def _maybe_kb_reply(self, message: discord.Message, cfg: dict) -> bool:
        """KB auto-replies (kb_replies): answer member questions from the
        knowledge base with the configured tone. Returns True when replied."""
        kb = cfg.get("kb_replies") or {}
        if not kb.get("enabled") or not ai.is_configured():
            return False
        if await asyncio.to_thread(privacy.is_opted_out, message.author.id):
            return False
        text = (message.content or "").strip()
        mentioned = bool(self.user and self.user in message.mentions)
        ref = message.reference.resolved if message.reference else None
        replied_to_me = bool(
            self.user and getattr(getattr(ref, "author", None), "id", None) == self.user.id
        )
        addressed = mentioned or replied_to_me
        if kb.get("mention_only", True):
            if not addressed:
                return False
        elif not addressed and "?" not in text:
            return False   # unaddressed statements aren't questions to answer
        question = re.sub(r"<@!?\d+>", "", text).strip()
        if len(question.split()) < max(1, int(kb.get("min_words") or 3)):
            return False
        key = (message.guild.id, message.author.id)
        if time.monotonic() - _kb_reply_last.get(key, 0.0) < 30:
            return False
        _kb_reply_last[key] = time.monotonic()

        system, confident = await asyncio.to_thread(
            knowledge.grounded_with_confidence, message.guild.id, question
        )
        if system is None:
            return False   # no knowledge base yet
        if not confident:
            await self._escalate_type(
                message.guild, "ai_kb",
                f"KB couldn't answer {message.author.mention} in "
                f"{message.channel.mention}: “{question[:120]}” — {message.jump_url}",
                user_id=message.author.id,
            )
            if kb.get("low_confidence_fallback"):
                await governor.safe(message.reply(
                    "✅ I've passed your question along to the moderators — "
                    "you'll get an answer shortly.",
                    mention_author=False,
                ), what="kb fallback reply")
                return True
            return False

        length = {"short": "Answer in one or two sentences.",
                  "medium": "Answer in a short paragraph.",
                  "long": "Answer thoroughly, but stay on topic."}
        emoji_use = {"none": "Do not use emojis.",
                     "some": "An emoji or two is fine.",
                     "lots": "Use plenty of fitting emojis."}
        formality = {"casual": "Keep the tone casual and friendly.",
                     "neutral": "Keep the tone neutral.",
                     "formal": "Keep the tone professional and polite."}
        personalities = {
            "professional_support": "You are a professional support assistant — clear, helpful and reassuring.",
            "friendly": "You are a warm, friendly community helper.",
            "expert": "You are a knowledgeable expert who answers precisely and confidently.",
            "concise": "You are terse and to the point — no filler.",
            "community_manager": "You are an energetic community manager who keeps people engaged.",
        }
        persona = personalities.get(kb.get("personality") or "professional_support",
                                    personalities["professional_support"])
        tone = " ".join((
            persona,
            length.get(kb.get("reply_length") or "medium", length["medium"]),
            emoji_use.get(kb.get("emoji_usage") or "some", emoji_use["some"]),
            formality.get(kb.get("formality") or "casual", formality["casual"]),
        ))
        custom = (kb.get("custom_instructions") or "").strip()
        if custom:
            tone += f"\n\nAdditional rules from the server admins:\n{custom[:1200]}"
        result = await asyncio.to_thread(ai.complete, f"{system}\n\n{tone}", question, guild_id=message.guild.id)
        if result is None or not result.text:
            return False
        if knowledge.is_no_answer(result.text):
            # The model affirmed the KB has no answer (or that its sources disagree)
            # — forward to the mods instead of posting "I don't know" into the
            # channel. Silent unless the fallback ack is enabled.
            why = ("KB sources conflict on a question from" if knowledge.is_conflict(result.text)
                   else "KB couldn't answer")
            await self._escalate_type(
                message.guild, "ai_kb",
                f"{why} {message.author.mention} in "
                f"{message.channel.mention}: “{question[:120]}” — {message.jump_url}",
                user_id=message.author.id,
            )
            if kb.get("low_confidence_fallback"):
                await governor.safe(message.reply(
                    "✅ I've passed your question along to the moderators — "
                    "you'll get an answer shortly.",
                    mention_author=False,
                ), what="kb no-answer ack")
                return True
            return False
        await asyncio.to_thread(self._log_ai, message.guild.id, message.author.id, result)
        parts = reply_split.split_reply(linkify_channels(message.guild, result.text))
        for i, part in enumerate(parts):
            if i == 0:
                await governor.safe(message.reply(part, mention_author=False), what="kb auto-reply")
            else:
                await governor.safe(message.channel.send(part), what="kb auto-reply (cont.)")
        return True

    async def _maybe_auto_respond(self, message: discord.Message) -> bool:
        responses = await asyncio.to_thread(content_runtime.load_responses, message.guild.id)
        if not responses:
            return False
        hit = content_runtime.match_response(message.content or "", responses)
        if hit is None or not content_runtime.cooldown_ok(message.guild.id, hit):
            return False
        await governor.safe(message.reply(linkify_channels(message.guild, hit["response"]), mention_author=False),
                            what="auto-response")
        return True

    async def _execute_action(self, message: discord.Message, decision: dict,
                              cfg: dict | None = None) -> str:
        action = decision["action"]
        member = message.author
        guild_id = message.guild.id
        reason = f"Guildizer: {decision['detail']}"
        # auto_clean: how long the bot's own warning text stays up (0 = keep)
        warn_secs = int(((cfg or {}).get("auto_clean") or {}).get("warn_messages_seconds") or 0)
        await governor.safe(message.delete(), what="delete flagged message")
        if action == "warn":
            await governor.safe(
                message.channel.send(moderation.warning_text(decision["category"]),
                                     delete_after=warn_secs or None),
                what="post warning",
            )
            escalation = await asyncio.to_thread(
                self._record_automod_warning, guild_id, member.id,
                str(member), decision["detail"],
            )
            if not escalation:
                await self._apply_xp_penalty(guild_id, member.id, str(member), "warn", key=str(message.id))
                return "warned"
            esc_action = escalation["action"]
            why = ladder_protected(message.guild, member)
            if why:
                # Owner / administrators / anyone at or above the bot can't (or must not) be punished
                # automatically. The warning still counts; the escalation is skipped and recorded.
                await asyncio.to_thread(self._log, guild_id, "warning", "protected", member.id, str(member),
                                        message.channel.id, f"Ladder {esc_action} skipped: {why}")
                await self._apply_xp_penalty(guild_id, member.id, str(member), "warn", key=str(message.id))
                return "warned+protected"
            if await asyncio.to_thread(mod_approvals.hold_escalation, guild_id, member.id,
                                       str(member), escalation, (cfg or {}).get("warn_ladder")):
                # waits in the dashboard approval queue; nothing is executed or reset yet,
                # so only the plain warn penalty applies now
                await self._apply_xp_penalty(guild_id, member.id, str(member), "warn", key=str(message.id))
                return f"warned+held_{esc_action}"
            if esc_action == "timeout":
                await governor.safe(
                    member.timeout(timedelta(minutes=escalation["minutes"]), reason=reason),
                    what="ladder timeout",
                )
            elif esc_action == "kick":
                await governor.safe(member.kick(reason=reason), what="ladder kick")
            elif esc_action == "ban":
                await appeals.before_ban(self, member, cfg, f"reached {escalation.get('at', 'too many')} warnings")
                await governor.safe(member.ban(reason=reason, delete_message_days=0), what="ladder ban")
            await self._apply_xp_penalty(guild_id, member.id, str(member), esc_action, key=str(message.id))
            return f"warned+{esc_action}"
        if action == "timeout":
            mins = max(1, int(decision.get("timeout_minutes") or 10))
            await governor.safe(member.timeout(timedelta(minutes=mins), reason=reason), what="timeout")
            await self._apply_xp_penalty(guild_id, member.id, str(member), "timeout", key=str(message.id))
            return "timeout"
        if action == "kick":
            await governor.safe(member.kick(reason=reason), what="kick")
            await self._apply_xp_penalty(guild_id, member.id, str(member), "kick", key=str(message.id))
            return "kick"
        if action == "ban":
            await appeals.before_ban(self, member, cfg, decision["detail"])
            await governor.safe(member.ban(reason=reason, delete_message_days=1), what="ban")
            await self._apply_xp_penalty(guild_id, member.id, str(member), "ban", key=str(message.id))
            return "ban"
        return "deleted"

    async def _apply_xp_penalty(self, guild_id: int, user_id: int, username: str,
                                kind: str, key=None) -> None:
        """Moderation XP penalty (leveling2.penalty_*). No-op when disabled."""
        if kind in ("warn", "timeout", "kick", "ban"):
            await asyncio.to_thread(self._do_apply_penalty, guild_id, user_id, username, kind, key)

    async def _raid_activated(self, guild: discord.Guild, cfg: dict) -> None:
        secs = raid_guard.seconds_remaining(guild.id)
        log.warning("Raid mode activated for guild %s (%ds)", guild.id, secs)
        await asyncio.to_thread(
            self._log, guild.id, "raid", "restricted", None, None, None,
            raid_guard.explain(raid_guard.why(guild.id)), {"raid": raid_guard.why(guild.id)},
        )
        await asyncio.to_thread(
            automation_runtime.dispatch_event, guild.id, "raid_activated",
            {"seconds_remaining": secs},
        )
        await admin_alerts.post(guild, cfg, "raid",
                                f"Raid mode activated in **{guild.name}** for {secs}s.")
        await asyncio.to_thread(self._notify_owner_raid, guild.id, guild.name, secs)
        if not cfg.get("rg_notify"):
            return
        ch_id = cfg.get("rg_notify_channel_id")
        channel = guild.get_channel(int(ch_id)) if ch_id else guild.system_channel
        if channel and hasattr(channel, "send"):
            await governor.safe(channel.send(raid_guard.activation_notice(secs)), what="raid notice")

    def _notify_owner_raid(self, guild_id: int, guild_name: str, secs: int) -> None:
        """Dashboard alert for the server owner (in-app bell + web push). Best-effort."""
        db = SessionLocal()
        try:
            import access
            guild_row = db.get(Guild, guild_id)
            if guild_row and guild_row.owner_id:
                access.notify(
                    db, guild_row.owner_id, "🚨 Raid mode activated",
                    f"Coordinated join/spam detected in {guild_name or 'your server'} — "
                    f"locked down for {secs}s.", "error",
                )
            db.commit()
        except Exception:  # noqa: BLE001
            db.rollback()
        finally:
            db.close()
            SessionLocal.remove()

    # --- leveling / XP ----------------------------------------------------------
    async def _maybe_award_xp(self, message: discord.Message) -> bool:
        """Returns True when leveling counted this message (levels enabled)."""
        cfg = await asyncio.to_thread(self._load_leveling, message.guild.id)
        if cfg and (cfg.get("streaks") or {}).get("enabled"):
            await self._count_streak(message, cfg["streaks"])
        if not cfg or not cfg.get("levels_enabled"):
            return False
        result = await asyncio.to_thread(
            self._do_award_xp, message.guild.id, message.author.id, str(message.author), cfg,
            _avatar_key(message.author),
        )
        if result is None:
            return True
        leveled_up, new_level = result
        if leveled_up:
            await self._announce_level_up(message.guild, message.author, new_level,
                                          cfg, message.channel)
        return True

    async def _count_streak(self, message: discord.Message, streak_cfg: dict) -> None:
        """Activity streaks (streaks.py): one write per member per day, a post at milestones."""
        import streaks
        author = message.author
        note = await asyncio.to_thread(streaks.touch, message.guild.id, author.id,
                                       getattr(author, "display_name", None) or author.name, streak_cfg)
        if note and hasattr(message.channel, "send"):
            await governor.safe(message.channel.send(note, allowed_mentions=discord.AllowedMentions.none()),
                                what="streak milestone")

    async def _announce_level_up(self, guild: discord.Guild, member, new_level: int,
                                 cfg: dict, fallback_channel) -> None:
        """Level-up announce (template + auto-delete) and level→role rewards."""
        l2 = cfg.get("leveling2") or {}
        if cfg.get("announce_level_up", True):
            text = leveling.render_levelup(
                cfg.get("levelup_message"),
                mention=member.mention, username=str(member), level=new_level,
            )
            # AI-generated congratulations line (Pro parity with Telegizer). Adds a
            # fresh, varied sentence under the template; falls back silently when
            # AI is unavailable or errors so the plain announce always lands.
            if l2.get("ai_levelup") and ai.is_configured():
                try:
                    res = await asyncio.to_thread(
                        ai.complete,
                        "You write a single short, upbeat congratulations line for a "
                        "Discord member who just leveled up. One sentence, no quotes.",
                        f"{member.display_name} just reached level {new_level}.",
                        40, guild.id,
                    )
                    if res and res.text:
                        text = f"{text}\n{res.text.strip()[:300]}"
                except Exception:  # noqa: BLE001 — never block the announce
                    pass
            delete_after = int(l2.get("levelup_delete_after_seconds") or 0) or None
            ch_id = cfg.get("levelup_channel_id")
            channel = guild.get_channel(int(ch_id)) if ch_id else fallback_channel
            if channel and hasattr(channel, "send"):
                await governor.safe(channel.send(text, delete_after=delete_after),
                                    what="level-up announce")
        rewards = l2.get("role_rewards") or []
        due = []
        for r in rewards:
            if int(r.get("level") or 0) <= new_level and r.get("role_id"):
                role = guild.get_role(int(r["role_id"]))
                if role is not None and role not in member.roles and _reward_role_ok(role):
                    if l2.get("role_reward_approval"):
                        await asyncio.to_thread(mod_approvals.hold_rank, guild.id, member.id, str(member), role.id)
                        continue
                    due.append(role)
        if due:
            if await governor.safe(
                member.add_roles(*due, reason=f"Guildizer level {new_level} reward"),
                what="level role reward",
            ):
                await asyncio.to_thread(role_policy.audit_grant, guild.id, member.id, str(member), "level_grant",
                                        f"Level {new_level}: " + ", ".join(str(getattr(r, "name", r.id)) for r in due))
        if l2.get("role_reward_mode") == "replace":
            await self._drop_superseded(guild, member, new_level, rewards)

    # --- team invitations (Accept / Decline buttons in a DM) --------------------
    @staticmethod
    def _answer_team_invite(invite_id: int, user_id: int, username, accept: bool):
        import team_direct
        db = SessionLocal()
        try:
            status, info = team_direct.respond(db, invite_id, user_id, username, accept)
            return team_direct.reply_text(status, info), status
        except Exception:  # noqa: BLE001
            db.rollback()
            log.exception("team invite response failed")
            return "Something went wrong. Please try again.", "error"
        finally:
            db.close()
            SessionLocal.remove()

    async def on_interaction(self, interaction: discord.Interaction) -> None:
        """Only the invitation buttons (custom_id gti:<a|r>:<id>) are handled here; slash
        commands go through the command tree as before."""
        if interaction.type != discord.InteractionType.component:
            return
        cid = str((interaction.data or {}).get("custom_id") or "")
        if cid.startswith("gz:dm:"):
            if self.custom_bot_id is None:
                await self._official_dm_button(interaction, cid)
            return
        if not cid.startswith("gti:"):
            return
        try:
            _, action, raw_id = cid.split(":")
            invite_id = int(raw_id)
        except ValueError:
            return
        text, status = await asyncio.to_thread(
            CoreMixin._answer_team_invite, invite_id, interaction.user.id,
            interaction.user.display_name, action == "a")
        try:
            if status == "not_you":
                await interaction.response.send_message("This invitation is not for you.", ephemeral=True)
            else:
                await interaction.response.edit_message(content=text, view=None)
        except Exception:  # noqa: BLE001 — a stale interaction must never raise
            log.debug("team invite reply failed", exc_info=True)

    # --- member events (join gate, lockdown, welcome/leave, auto-roles) ---------
    async def on_member_join(self, member: discord.Member) -> None:
        if not serves(self, member.guild.id):
            return
        if member.bot:
            await bot_policy.handle_bot_join(self, member)
            return
        try:
            if await shared_bans.enforce_join(member):
                return
        except Exception:  # noqa: BLE001 - a failed check must not block the welcome
            log.exception("shared ban check failed for guild %s", member.guild.id)
        try:
            if await spam_list.enforce_join(member):
                return
        except Exception:  # noqa: BLE001
            log.exception("spam list check failed for guild %s", member.guild.id)
        await asyncio.to_thread(member_presence.record_joined, member.guild.id, member.id)
        mod = await asyncio.to_thread(self._load_moderation, member.guild.id)
        if mod:
            # account-age join gate
            min_days = mod.get("jg_min_account_age_days", 0)
            if min_days and member.created_at:
                age = discord.utils.utcnow() - member.created_at
                if age.days < min_days:
                    if await governor.safe(
                        member.kick(reason=f"Guildizer join gate: account < {min_days}d"),
                        what="join-gate kick",
                    ):
                        await asyncio.to_thread(
                            self._log, member.guild.id, "join_gate", "kick", member.id,
                            str(member), None, f"Account age {age.days}d < {min_days}d",
                        )
                    return

            # raid lockdown (auto or manual) — restrict newcomers
            if raid_guard.is_locked_down(member.guild.id, mod.get("manual_lockdown_until"), mod):
                taken = await self._lockdown_joiner(member, mod)
                await asyncio.to_thread(
                    self._log, member.guild.id, "lockdown_join", taken, member.id,
                    str(member), None, "Joined during lockdown",
                )
                if taken == "kick":
                    return

        # join captcha: quarantine role + challenge in #verify (Phase 11).
        # verify_on="first_message" defers the challenge until the member speaks
        # (handled in on_message), so lurkers aren't gated until they participate.
        vcfg = (mod or {}).get("verification") or {}
        if vcfg.get("enabled") and vcfg.get("verify_on", "join") == "join":
            await self._start_verification(member, vcfg)

        # welcome message + auto-roles
        cfg = await asyncio.to_thread(self._load_member_settings, member.guild.id)
        if not cfg:
            return
        if cfg["autorole_enabled"] and cfg["autorole_ids"]:
            roles = [member.guild.get_role(int(rid)) for rid in cfg["autorole_ids"]]
            roles = [r for r in roles if r is not None and _reward_role_ok(r)]
            if roles:
                await governor.safe(
                    member.add_roles(*roles, reason="Guildizer auto-role"), what="auto-role"
                )
        if cfg["welcome_enabled"] and cfg["welcome_channel_id"]:
            await self._send_welcome(member, cfg)

        # optional private welcome DM (independent of the channel welcome)
        w2 = cfg.get("welcome2") or {}
        if w2.get("dm_enabled") and w2.get("dm_message"):
            await governor.safe(
                member.send(settings_mod.render_message(
                    w2["dm_message"], member=member, guild=member.guild, bot_key=self.custom_bot_id or 0)[:2000]),
                what="welcome DM",
            )

        await asyncio.to_thread(stats_runtime.bump_daily, member.guild.id, joins=1)
        attribution = await invite_tracking.attribute_join(member.guild)
        if attribution is not None:
            code, inviter_id, inviter_name = attribution
            if inviter_id != member.id:
                xp = await asyncio.to_thread(
                    invite_tracking.record_join, member.guild.id, code,
                    inviter_id, inviter_name, member.id, str(member),
                )
                await asyncio.to_thread(
                    self._log, member.guild.id, "referral", "join", member.id,
                    str(member), None,
                    f"invited by {inviter_name or inviter_id} via {code}"
                    + (f" (+{xp} XP)" if xp else ""),
                )

        await self._run_workflows("member_join", member.guild, member=member)
        await asyncio.to_thread(
            automation_runtime.dispatch_event, member.guild.id, "member_join",
            {"user_id": str(member.id), "username": str(member)},
        )

    async def _start_verification(self, member: discord.Member, vcfg: dict) -> None:
        guild = member.guild
        # lazy setup: create role/channel on first use (admin enabled it in the dashboard)
        if not (vcfg.get("role_id") and guild.get_role(int(vcfg["role_id"]))):
            ids = await verification.ensure_setup(guild, vcfg)
            if ids is None:
                return
            await asyncio.to_thread(verification.save_setup_ids, guild.id,
                                    ids["role_id"], ids["channel_id"])
            vcfg = {**vcfg, "role_id": str(ids["role_id"]), "channel_id": str(ids["channel_id"])}
        role = guild.get_role(int(vcfg["role_id"]))
        channel = guild.get_channel(int(vcfg["channel_id"])) if vcfg.get("channel_id") else None
        if role is None or channel is None:
            return
        if not await governor.safe(
            member.add_roles(role, reason="Guildizer: verification pending"), what="verify role"
        ):
            return
        await asyncio.to_thread(verification.create_pending, guild.id, member.id,
                                str(member), vcfg)
        mins = max(1, int(vcfg.get("timeout_seconds", 300)) // 60)
        msg = await governor.safe(
            channel.send(
                f"👋 {member.mention} — verify within {mins} min to unlock the server.",
                view=verification.challenge_view(guild.id, member.id),
            ),
            what="post verification challenge",
        )
        if msg:
            await asyncio.to_thread(verification.set_challenge_message, guild.id,
                                    member.id, channel.id, msg.id)

    async def _maybe_first_message_verify(self, message: discord.Message, vcfg: dict) -> bool:
        """verify_on="first_message": gate a member the first time they post.
        Returns True when the message was handled (deleted + challenge started or
        the member is mid-challenge), so the caller stops processing it."""
        member = message.author
        guild = message.guild
        # already mid-challenge (has the Unverified role) — keep them quiet
        role_id = vcfg.get("role_id")
        if role_id and any(str(r.id) == str(role_id) for r in getattr(member, "roles", [])):
            await governor.safe(message.delete(), what="first-msg verify (pending) delete")
            return True
        # already verified once — let them speak
        if await asyncio.to_thread(verification.is_verified, guild.id, member.id):
            return False
        # first message from an unverified member: delete it and start the captcha
        await governor.safe(message.delete(), what="first-msg verify delete")
        await self._start_verification(member, vcfg)
        return True

    async def _send_welcome(self, member: discord.Member, cfg: dict) -> None:
        guild = member.guild
        channel = guild.get_channel(int(cfg["welcome_channel_id"]))
        if channel is None or not hasattr(channel, "send"):
            return
        text = settings_mod.render_message(cfg["welcome_message"], member=member, guild=guild, bot_key=self.custom_bot_id or 0)
        w2 = cfg.get("welcome2") or {}
        if w2.get("ai_welcome") and ai.is_configured():
            result = await asyncio.to_thread(
                ai.complete,
                "Write ONE short, warm, original welcome sentence for a new Discord "
                "member. No emojis spam, no quotes around it.",
                f"Member name: {member.display_name}. Server: {guild.name}.",
                60, guild.id,
            )
            if result is not None and result.text:
                await asyncio.to_thread(self._log_ai, guild.id, member.id, result)
                text = f"{text}\n{result.text}" if text else result.text
        delete_after = int(w2.get("delete_after_seconds") or 0) or None
        rules_emoji = "📜"
        # #channel names in the rules become clickable too, like in the welcome text
        rules_text = mentions.linkify(str(w2.get("rules_text") or ""), guild, self.custom_bot_id or 0, roles=False)
        if w2.get("use_embed"):
            embed = discord.Embed(description=text or None, color=0x5865F2)
            embed.set_author(name=f"Welcome, {member.display_name}!",
                             icon_url=member.display_avatar.url)
            if rules_text:
                embed.add_field(name=f"{rules_emoji} Rules", value=rules_text[:1024], inline=False)
            if w2.get("image_url"):
                embed.set_image(url=w2["image_url"])
            await governor.safe(channel.send(embed=embed, delete_after=delete_after),
                                what="welcome embed")
        else:
            if rules_text:
                rules = f"{rules_emoji} {rules_text}"
                text = f"{text}\n\n{rules}" if text else rules
            if text:
                await governor.safe(channel.send(text, delete_after=delete_after), what="welcome")

    async def _lockdown_joiner(self, member: discord.Member, cfg: dict) -> str:
        if cfg.get("rg_lockdown_action") == "kick":
            return "kick" if await governor.safe(
                member.kick(reason="Guildizer raid lockdown"), what="lockdown kick"
            ) else "none"
        mins = cfg.get("rg_lockdown_minutes", 10)
        return "timeout" if await governor.safe(
            member.timeout(timedelta(minutes=mins), reason="Guildizer raid lockdown"),
            what="lockdown timeout",
        ) else "none"

    # --- anti-nuke guard (destructive admin actions, from the live audit log) ----
    async def on_audit_log_entry_create(self, entry: discord.AuditLogEntry) -> None:
        if not serves(self, entry.guild.id):
            return
        try:
            await anti_nuke.handle_entry(self, entry)
        except Exception:  # noqa: BLE001 - the guard must never break the event loop
            log.exception("anti-nuke handling failed for guild %s", entry.guild.id)

    async def on_raw_thread_delete(self, payload: discord.RawThreadDeleteEvent) -> None:
        if payload.guild_id is None or not serves(self, payload.guild_id):
            return
        # an admin hand-deleted a ticket thread — drop its open-ticket record
        await asyncio.to_thread(tickets.forget_thread, payload.guild_id, payload.thread_id)

    async def on_member_ban(self, guild: discord.Guild, user) -> None:
        if not serves(self, guild.id):
            return
        if not getattr(user, "bot", False):
            await asyncio.to_thread(member_presence.record_banned, guild.id, user.id)
        try:
            await shared_bans.on_ban(guild, user)
        except Exception:  # noqa: BLE001 - sharing must never break the event loop
            log.exception("sharing a ban failed for guild %s", guild.id)
        # Its own task: it waits a few seconds for the ban to settle (spam_list.py).
        asyncio.get_running_loop().create_task(self._spam_list_ban(guild, user))

    async def on_member_unban(self, guild: discord.Guild, user) -> None:
        if not serves(self, guild.id):
            return
        try:
            await asyncio.to_thread(shared_bans._db, moderation_runtime.cancel_unban, guild.id, user.id)
            await shared_bans.on_unban(guild, user)
        except Exception:  # noqa: BLE001
            log.exception("unban handling failed for guild %s", guild.id)
        await asyncio.to_thread(spam_list.withdraw, guild.id, user.id)

    @staticmethod
    async def _spam_list_ban(guild, user) -> None:
        try:
            await spam_list.on_ban(guild, user)
        except Exception:  # noqa: BLE001
            log.exception("spam list: ban in %s not recorded", guild.id)

    async def on_member_remove(self, member: discord.Member) -> None:
        if not serves(self, member.guild.id):
            return
        if not member.bot:
            await asyncio.to_thread(member_presence.record_left, member.guild.id, member.id)
            await asyncio.to_thread(stats_runtime.bump_daily, member.guild.id, leaves=1)
            await self._run_workflows("member_leave", member.guild, member=member)
            await asyncio.to_thread(
                automation_runtime.dispatch_event, member.guild.id, "member_leave",
                {"user_id": str(member.id), "username": str(member)},
            )
        cfg = await asyncio.to_thread(self._load_member_settings, member.guild.id)
        if not cfg or not (cfg["leave_enabled"] and cfg["leave_channel_id"]):
            return
        await self._send_to_channel(
            member.guild, cfg["leave_channel_id"],
            settings_mod.render_message(cfg["leave_message"], member=member, guild=member.guild, bot_key=self.custom_bot_id or 0),
        )

    async def on_member_update(self, before: discord.Member,
                               after: discord.Member) -> None:
        if not serves(self, after.guild.id):
            return
        if self.user is not None and after.id == self.user.id                 and {r.id for r in before.roles} != {r.id for r in after.roles}:
            # A role was taken off (or given to) the bot itself. The role history
            # below still records it, as before.
            await self._check_own_permissions(after.guild)
        # Role changes made OUTSIDE Guildizer (in Discord, or by another bot) join the award
        # history. We wait a few seconds so a change Guildizer made itself has time to write its
        # own row first; audit_external then skips anything already recorded with a real source.
        if {r.id for r in before.roles} != {r.id for r in after.roles}:
            b, a = {r.id: r for r in before.roles}, {r.id: r for r in after.roles}
            added = [a[i].name for i in a.keys() - b.keys()]
            removed = [b[i].name for i in b.keys() - a.keys()]
            asyncio.create_task(self._audit_external_roles(after, added, removed))
        # Boost tracking (Phase 4 native): premium_since transitions only.
        if before.premium_since == after.premium_since:
            return
        await boosts.handle_member_update(self, before, after)

    async def _audit_external_roles(self, member, added, removed) -> None:
        try:
            await asyncio.sleep(5)
            await asyncio.to_thread(role_policy.audit_external, member.guild.id, member.id,
                                    str(member), added[:10], removed[:10])
        except Exception:  # noqa: BLE001 - history is best-effort, never affects the bot
            log.exception("external role audit failed")

    # --- automation engine (Phase 13) -------------------------------------------
    async def _run_workflows(self, trigger_type: str, guild: discord.Guild, *,
                             member=None, channel=None, text: str | None = None,
                             emoji: str | None = None) -> None:
        flows = await asyncio.to_thread(
            automation_runtime.load_workflows, guild.id, trigger_type
        )
        for wf in flows:
            if not automation_runtime.matches(
                wf, text=text, channel_id=channel.id if channel else None, emoji=emoji,
            ):
                continue
            if not automation_runtime.cooldown_ok(wf):
                continue
            status, detail = "ok", None
            try:
                await self._run_workflow_actions(wf, guild, member=member, channel=channel)
            except Exception as exc:  # noqa: BLE001
                status, detail = "error", str(exc)[:300]
                log.exception("workflow %s failed", wf["id"])
            await asyncio.to_thread(
                automation_runtime.record_execution, wf["id"], guild.id, status, detail
            )
            if status == "error":
                await self._escalate_type(
                    guild, "automation", f"Workflow “{wf['name']}” failed: {detail}"
                )

    async def _run_workflow_actions(self, wf: dict, guild: discord.Guild, *,
                                    member=None, channel=None) -> None:
        username = str(member) if member is not None else ""
        for action in (wf.get("actions") or [])[:5]:
            atype = action.get("type")
            if atype == "send_message":
                target = None
                if action.get("channel_id"):
                    target = guild.get_channel(int(action["channel_id"]))
                if target is None:
                    target = channel
                text = automation_runtime.render(
                    action.get("text") or "", username=username,
                    server=guild.name or "", channel=getattr(channel, "name", "") or "",
                )
                if target is not None and hasattr(target, "send") and text:
                    await governor.safe(target.send(text), what="workflow send")
            elif atype in ("add_role", "remove_role") and member is not None:
                role = guild.get_role(int(action.get("role_id") or 0))
                if role is not None and atype == "add_role" and not _reward_role_ok(role):
                    log.warning("workflow %s tried to grant privileged role %s - skipped", wf["id"], role.id)
                    role = None
                if role is not None:
                    coro = (member.add_roles if atype == "add_role" else member.remove_roles)(
                        role, reason=f"Guildizer workflow: {wf['name']}"
                    )
                    await governor.safe(coro, what=f"workflow {atype}")
            elif atype == "timeout" and member is not None:
                mins = max(1, min(40320, int(action.get("minutes") or 10)))
                await governor.safe(
                    member.timeout(timedelta(minutes=mins),
                                   reason=f"Guildizer workflow: {wf['name']}"),
                    what="workflow timeout",
                )
            elif atype == "webhook" and action.get("url"):
                await asyncio.to_thread(
                    automation_runtime.post_workflow_webhook, action["url"],
                    {"event": "workflow_fired", "workflow": wf["name"],
                     "guild_id": str(guild.id), "user": username},
                )

    async def _maybe_mirror(self, message: discord.Message) -> None:
        rules = await asyncio.to_thread(
            automation_runtime.mirrors_for_channel, message.guild.id, message.channel.id
        )
        if not rules:
            return
        content = message.content or ""
        for att in message.attachments:
            content = content + ("\n" if content else "") + att.url
        if not content:
            return
        for rule in rules:
            url = rule["webhook_url"]
            if not url:
                dest = self.get_channel(int(rule["dest_channel_id"]))
                if dest is None or not hasattr(dest, "create_webhook"):
                    await asyncio.to_thread(
                        automation_runtime.save_mirror_webhook, rule["id"], None,
                        "Destination channel not reachable by this bot.",
                    )
                    continue
                try:
                    hook = await dest.create_webhook(name="Guildizer Mirror")
                    url = hook.url
                    await asyncio.to_thread(
                        automation_runtime.save_mirror_webhook, rule["id"], url
                    )
                except (discord.Forbidden, discord.HTTPException) as exc:
                    await asyncio.to_thread(
                        automation_runtime.save_mirror_webhook, rule["id"], None, str(exc)[:200]
                    )
                    continue
            try:
                webhook = discord.Webhook.from_url(url, client=self)
                await webhook.send(
                    content[:2000],
                    username=message.author.display_name[:80],
                    avatar_url=message.author.display_avatar.url,
                )
                await asyncio.to_thread(automation_runtime.bump_mirror, rule["id"])
            except (discord.NotFound, discord.Forbidden):
                # webhook was deleted on the destination side; recreate next time
                await asyncio.to_thread(
                    automation_runtime.save_mirror_webhook, rule["id"], None,
                    "Webhook missing - will recreate.",
                )
            except discord.HTTPException as exc:
                log.warning("mirror send failed for rule %s: %s", rule["id"], exc)

    async def on_app_command_completion(self, interaction: discord.Interaction, command) -> None:
        await asyncio.to_thread(
            stats_runtime.record_feature, interaction.guild_id,
            interaction.user.id if interaction.user else None,
            getattr(command, "qualified_name", None) or getattr(command, "name", "unknown"),
        )
        # Per-command cleanup of the public reply (official AND custom bots): persisted job + timer.
        await command_cleanup.schedule_for_interaction(
            interaction, getattr(command, "qualified_name", None) or getattr(command, "name", ""))

    async def on_invite_create(self, invite: discord.Invite) -> None:
        if invite.guild is not None and serves(self, invite.guild.id):
            guild = self.get_guild(invite.guild.id)
            if guild is not None:
                await invite_tracking.refresh_guild(guild)

    async def on_invite_delete(self, invite: discord.Invite) -> None:
        if invite.guild is not None and serves(self, invite.guild.id):
            guild = self.get_guild(invite.guild.id)
            if guild is not None:
                await invite_tracking.refresh_guild(guild)

    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent) -> None:
        if payload.guild_id is None or not serves(self, payload.guild_id):
            return
        guild = self.get_guild(payload.guild_id)
        if guild is None:
            return
        await starboard.handle_reaction(self, payload, guild, add=True)
        member = payload.member or guild.get_member(payload.user_id)
        if member is None or member.bot:
            return
        channel = guild.get_channel(payload.channel_id)
        await self_roles.handle_reaction(self, payload, member, add=True)
        await self._maybe_award_reaction_xp(guild, payload, channel)
        await self._run_workflows("reaction_add", guild, member=member, channel=channel,
                                  emoji=str(payload.emoji))

    async def on_raw_reaction_remove(self, payload: discord.RawReactionActionEvent) -> None:
        if payload.guild_id is None or not serves(self, payload.guild_id):
            return
        guild = self.get_guild(payload.guild_id)
        if guild is None:
            return
        await starboard.handle_reaction(self, payload, guild, add=False)
        # raw remove events never carry .member; resolve from the cache instead
        member = guild.get_member(payload.user_id)
        if member is None or member.bot:
            return
        await self_roles.handle_reaction(self, payload, member, add=False)

    async def _maybe_award_reaction_xp(self, guild: discord.Guild,
                                       payload: discord.RawReactionActionEvent,
                                       channel) -> None:
        """leveling2: XP for the author of a message that received a reaction,
        with its own per-author cooldown. Self-reactions never count."""
        author_id = getattr(payload, "message_author_id", None)
        if not author_id or author_id == payload.user_id:
            return
        cfg = await asyncio.to_thread(self._load_leveling, guild.id)
        if not cfg or not cfg.get("levels_enabled"):
            return
        l2 = cfg.get("leveling2") or {}
        amount = int(l2.get("xp_per_reaction") or 0)
        if amount <= 0:
            return
        author = guild.get_member(author_id)
        if author is None or author.bot:
            return
        cooldown = max(0, int(l2.get("reaction_cooldown_seconds") or 0))
        key = (guild.id, author_id)
        if time.monotonic() - _reaction_xp_last.get(key, 0.0) < cooldown:
            return
        _reaction_xp_last[key] = time.monotonic()
        result = await asyncio.to_thread(
            self._do_add_xp, guild.id, author_id, str(author), amount, "reaction"
        )
        if result and result[0]:
            await self._announce_level_up(guild, author, result[1], cfg, channel)

    async def _send_to_channel(self, guild: discord.Guild, channel_id: int, content: str) -> None:
        if not content:
            return
        channel = guild.get_channel(int(channel_id))
        if channel is None or not hasattr(channel, "send"):
            return
        await governor.safe(channel.send(content), what="send channel message")

    # --- voice: join-to-create rooms + voice XP ----------------------------------
    async def on_voice_state_update(self, member: discord.Member,
                                    before: discord.VoiceState,
                                    after: discord.VoiceState) -> None:
        if not serves(self, member.guild.id):
            return
        cfg = await asyncio.to_thread(self._load_leveling, member.guild.id)
        if not cfg:
            return
        await voice_features.handle_voice_state(self, member, before, after,
                                                cfg.get("voice") or {})

    @tasks.loop(seconds=command_cleanup.sweep_interval())   # recovery only; timers do the clean-ups
    async def command_cleanup_loop(self) -> None:
        """Recover and run this bot's overdue command-cleanup jobs (restart / crash safety)."""
        try:
            await command_cleanup.sweep_once(self.application_id)
        except Exception:  # noqa: BLE001
            log.debug("command cleanup sweep failed", exc_info=True)

    @command_cleanup_loop.before_loop
    async def _before_command_cleanup_loop(self) -> None:
        await self.wait_until_ready()
        try:
            await command_cleanup.adopt_waiting(self.application_id)
        except Exception:  # noqa: BLE001
            log.debug("command cleanup: waiting jobs not adopted", exc_info=True)

    @tasks.loop(seconds=300)
    @_survives_errors
    async def voice_loop(self) -> None:
        """Every 5 minutes: award voice XP to active voice members and sweep
        empty temp rooms that event handling missed (e.g. across a restart)."""
        for gd in list(self.guilds):
            if not serves(self, gd.id):
                continue
            cfg = await asyncio.to_thread(self._load_leveling, gd.id)
            if not cfg:
                continue
            voice = cfg.get("voice") or {}
            if voice.get("j2c_enabled"):
                await voice_features.sweep_empty_rooms(self, gd)
            per_min = int(voice.get("xp_per_minute") or 0)
            if not cfg.get("levels_enabled") or per_min <= 0:
                continue
            members = voice_features.eligible_members(gd, voice)
            if not members:
                continue
            minutes = 5   # loop cadence
            ups = await asyncio.to_thread(
                voice_features.award_minutes, gd.id, members,
                per_min * minutes, minutes,
            )
            for uid, new_level, ch_id in ups:
                member = gd.get_member(uid)
                if member is not None:
                    await self._announce_level_up(gd, member, new_level, cfg,
                                                  gd.get_channel(ch_id))

    @voice_loop.before_loop
    async def _before_voice(self) -> None:
        await self.wait_until_ready()

    # --- periodic resync of dashboard command changes + routing refresh ---------
    @tasks.loop(seconds=60)
    @_survives_errors
    async def resync_commands(self) -> None:
        await asyncio.to_thread(refresh_routing_if_stale)
        if not (await asyncio.to_thread(work_pulse.pending, "minute"))["commands"]:
            return
        await command_registrar.resync_dirty(
            self, allow=lambda gid: self.get_guild(gid) is not None and serves(self, gid)
        )

    @resync_commands.before_loop
    async def _before_resync(self) -> None:
        await self.wait_until_ready()

    # --- post campaigns + self-role menus the dashboard flagged -----------------
    @tasks.loop(seconds=20)
    @_survives_errors
    async def post_campaigns(self) -> None:
        work = await asyncio.to_thread(work_pulse.pending)     # one small query instead of five reads
        pairs = await asyncio.to_thread(campaign_runtime.campaigns_to_post) if work["post"] else []
        for cid, gid in pairs:
            if not serves(self, gid):
                continue
            try:
                await campaign_views.post_campaign(self, cid)
            except Exception:  # noqa: BLE001
                log.exception("post_campaign failed for %s", cid)
        for cid, gid in (await asyncio.to_thread(campaign_runtime.campaigns_to_close) if work["close"] else []):
            if not serves(self, gid):
                continue
            try:
                ok = await campaign_views.close_post(self, cid)
            except Exception:  # noqa: BLE001
                log.exception("close_post failed for %s", cid)
                ok = False
            if not ok and await asyncio.to_thread(campaign_runtime.close_post_failed, cid):
                guild = self.get_guild(gid)
                if guild is not None:
                    await self._escalate_type(
                        guild, "automation",
                        "A campaign post couldn't be updated to show it has ended. "
                        "Submissions are already closed; edit or delete the post by hand.",
                    )
        for cid, gid in (await asyncio.to_thread(campaign_runtime.campaigns_to_unpost) if work["unpost"] else []):
            if not serves(self, gid):
                continue
            try:
                await campaign_views.unpost_campaign(self, cid)
            except Exception:  # noqa: BLE001
                log.exception("unpost_campaign failed for %s", cid)
        try:
            # The web process has no gateway, so review outcomes are queued for us.
            # Scope delivery to the guilds this identity serves so a custom bot
            # never consumes the official bot's notices (or vice versa).
            if work["notices"]:
                await campaign_views.deliver_review_notices(self, lambda gid: serves(self, gid))
        except Exception:  # noqa: BLE001
            log.exception("campaign review notices failed")
        try:
            await self_roles.process_pending(self)
        except Exception:  # noqa: BLE001
            log.exception("self-role post processing failed")
        try:
            await tickets.process_pending(self)
        except Exception:  # noqa: BLE001
            log.exception("ticket panel processing failed")
        try:
            await tickets.auto_close_inactive(self)
        except Exception:  # noqa: BLE001
            log.exception("ticket auto-close failed")
        try:
            await automod_sync.process_pending(self)
        except Exception:  # noqa: BLE001
            log.exception("native automod sync failed")
        try:
            if work["backups"]:
                await backups.process_pending(self)
        except Exception:  # noqa: BLE001
            log.exception("backup processing failed")

    @post_campaigns.before_loop
    async def _before_post(self) -> None:
        await self.wait_until_ready()

    # --- deliver due reminders (DM the user) -------------------------------------
    @tasks.loop(seconds=60)
    @_survives_errors
    async def deliver_reminders(self) -> None:
        if not (await asyncio.to_thread(work_pulse.pending, "minute"))["reminders"]:
            return
        due = await asyncio.to_thread(self._fetch_due_reminders)
        for rid, user_id, text, gid in due:
            # Each identity delivers reminders set in guilds it serves; the
            # official bot also takes guild-less (DM-context) reminders.
            if gid is not None:
                if not serves(self, gid):
                    continue
            elif self.custom_bot_id is not None:
                continue
            try:
                user = self.get_user(int(user_id)) or await self.fetch_user(int(user_id))
                if user is not None:
                    await governor.safe(user.send(f"⏰ Reminder: {text}"), what="reminder DM")
            except Exception:  # noqa: BLE001
                log.exception("reminder delivery failed for %s", user_id)
            finally:
                await asyncio.to_thread(self._mark_reminder_delivered, rid)

    @deliver_reminders.before_loop
    async def _before_reminders(self) -> None:
        await self.wait_until_ready()

    # --- execute due scheduled moderation work (tempban expiry) ------------------
    # --- data retention: cap the append-only tables (xp_events, audit logs, ...) ---
    @tasks.loop(hours=24)
    async def retention_loop(self) -> None:
        """Daily: roll expiring xp_events into xp_monthly, then prune the append-only
        tables. Dry-run by default (RETENTION_DRY_RUN=1) — it reports what it *would*
        delete and deletes nothing until that is set to 0. See backend/retention.py.

        Runs in a worker thread: the sweep is blocking DB work and must never stall the
        bot's event loop (and so its heartbeat).
        """
        try:
            import retention
            await asyncio.to_thread(mod_commands._db_call, report_review.forget_old)
            await asyncio.to_thread(retention.run_retention_sweep)
        except Exception as exc:
            log.error("retention sweep failed: %s", exc)

    @retention_loop.before_loop
    async def _before_retention(self) -> None:
        await self.wait_until_ready()

    # --- DMs the API queued (dm_outbox.py); official bot only ---------------------
    @tasks.loop(seconds=60)
    async def dm_outbox_loop(self) -> None:
        try:
            import dm_outbox
            if (await asyncio.to_thread(work_pulse.pending, "minute"))["dms"]:
                await dm_outbox.deliver(self)
        except Exception:  # noqa: BLE001
            log.exception("dm outbox delivery failed")

    @dm_outbox_loop.before_loop
    async def _before_dm_outbox(self) -> None:
        await self.wait_until_ready()

    # --- continuous raids: a new original tweet starts a raid --------------------------
    @tasks.loop(minutes=30)
    async def raid_auto_loop(self) -> None:
        """Every 30 minutes, a cheap DB check for automations that are due. Each X account is
        only fetched every 12 hours (see raid_auto.py); the spawned campaigns are posted by
        the normal campaign loop."""
        try:
            stats = await asyncio.to_thread(raid_auto.run_due)
            if stats.get("fetched") or stats.get("started"):
                log.info("raid automations: %s", stats)
        except Exception as exc:  # noqa: BLE001
            log.error("raid automation loop failed: %s", exc)

    @raid_auto_loop.before_loop
    async def _before_raid_auto_loop(self) -> None:
        await self.wait_until_ready()

    # --- giveaways: draw, announce, refresh entry counts (giveaways.py) ----------------
    @tasks.loop(seconds=60)
    async def giveaway_loop(self) -> None:
        try:
            if not (await asyncio.to_thread(work_pulse.pending, "minute"))["giveaways"]:
                return
            stats = await asyncio.to_thread(giveaways.run_due)
            if stats["drawn"] or stats["announced"]:
                log.info("giveaways: %s", stats)
        except Exception as exc:  # noqa: BLE001
            log.error("giveaway loop failed: %s", exc)

    @giveaway_loop.before_loop
    async def _before_giveaway_loop(self) -> None:
        await self.wait_until_ready()

    # --- quizzes: close, post, refresh answer counts, automatic quizzes (quizzes.py) ----
    @tasks.loop(minutes=1)          # same pace as Telegram's scheduler; half the idle queries of 30s
    async def quiz_loop(self) -> None:
        try:
            if not (await asyncio.to_thread(work_pulse.pending, "minute"))["quizzes"]:
                return
            stats = await asyncio.to_thread(quizzes.run_due)
            if any(stats.values()):
                log.info("quizzes: %s", stats)
        except Exception as exc:  # noqa: BLE001
            log.error("quiz loop failed: %s", exc)

    @quiz_loop.before_loop
    async def _before_quiz_loop(self) -> None:
        await self.wait_until_ready()

    # --- temporary roles, birthdays, live counters -------------------------------------
    @tasks.loop(minutes=1)
    async def temp_role_loop(self) -> None:
        await self._run_quietly("temporary roles", temp_roles.run_due, "temp_roles")

    @tasks.loop(minutes=10)
    async def birthday_loop(self) -> None:
        await self._run_quietly("birthdays", birthdays.run_due)

    @tasks.loop(minutes=1)
    async def counter_loop(self) -> None:
        await self._run_quietly("counters", counters.run_due, "counters")

    @tasks.loop(minutes=1)
    async def night_mode_loop(self) -> None:
        await self._run_quietly("night mode", night_mode.run_due, "night_mode")

    @tasks.loop(minutes=1)
    async def game_loop(self) -> None:
        await self._run_quietly("mini-games", games.run_due, "games")

    @staticmethod
    async def _run_quietly(name, job, queue=None) -> None:
        """One pass of a job that covers official and custom-bot servers. An error never ends its loop."""
        try:
            if queue and not (await asyncio.to_thread(work_pulse.pending, "minute"))[queue]:
                return
            n = await asyncio.to_thread(job)
            if n:
                log.info("%s: %s", name, n)
        except Exception as exc:  # noqa: BLE001
            log.error("%s loop failed: %s", name, exc)

    @temp_role_loop.before_loop
    @birthday_loop.before_loop
    @counter_loop.before_loop
    @night_mode_loop.before_loop
    @game_loop.before_loop
    async def _before_small_loops(self) -> None:
        await self.wait_until_ready()

    # --- social alerts: new videos, articles, posts and streams (social_alerts.py) -----
    @tasks.loop(minutes=1)
    async def social_alerts_loop(self) -> None:
        """Every minute, post for the alerts that are due, on official and custom-bot servers."""
        try:
            if not (await asyncio.to_thread(work_pulse.pending, "minute"))["social"]:
                return
            stats = await asyncio.to_thread(social_alerts.run_due)
            if stats["sent"]:
                log.info("social alerts: %s", stats)
        except Exception as exc:  # noqa: BLE001
            log.error("social alerts loop failed: %s", exc)

    @social_alerts_loop.before_loop
    async def _before_social_alerts_loop(self) -> None:
        await self.wait_until_ready()

    # --- campaign tasks: re-check X actions that had not shown up yet ----------------
    @tasks.loop(minutes=5)
    async def x_task_recheck_loop(self) -> None:
        """Every 5 minutes: re-verify pending X task submissions younger than 30 min
        (X can lag a minute or two). Upgrade-only; see campaign_runtime."""
        try:
            n = await asyncio.to_thread(campaign_runtime.recheck_pending_x_tasks)
            if n:
                log.info("x task re-check verified %s submission(s)", n)
            d = await asyncio.to_thread(campaign_runtime.flag_deleted_x_posts)
            if d:
                log.info("flagged %s deleted X post(s)", d)
        except Exception as exc:  # noqa: BLE001
            log.error("x task re-check failed: %s", exc)

    @x_task_recheck_loop.before_loop
    async def _before_x_task_recheck_loop(self) -> None:
        await self.wait_until_ready()

    # --- level -> role rewards that follow the level in every XP path ---------------
    @tasks.loop(minutes=5)
    async def level_role_loop(self) -> None:
        """Every 5 minutes: grant level-reward roles members have reached but do not
        hold yet (campaign/invite/boost XP, or a ladder edited after members already
        had the level). Grant-only, one page per server per tick. See level_roles.py."""
        try:
            for guild in list(self.guilds):
                if serves(self, guild.id):
                    await self._sync_level_roles(guild)
        except Exception as exc:  # noqa: BLE001
            log.error("level role sync failed: %s", exc)

    @level_role_loop.before_loop
    async def _before_level_role_loop(self) -> None:
        await self.wait_until_ready()

    async def _sync_level_roles(self, guild: discord.Guild) -> None:
        cfg = await asyncio.to_thread(self._load_leveling, guild.id)
        if not cfg or not cfg.get("levels_enabled"):
            return
        l2 = cfg.get("leveling2") or {}
        rewards = l2.get("role_rewards") or []
        if level_roles.min_reward_level(rewards) is None:
            return
        flag = l2.get("roles_resync_at")
        st = _role_sync_state.setdefault(guild.id, {"mark": None, "cursor": 0, "started": None, "flag": None})
        now = datetime.utcnow()
        full = bool(flag)
        if full:
            # Full resync after a ladder edit: everyone at/above the lowest reward.
            if st["flag"] != flag:
                st.update(flag=flag, cursor=0)
            since = None
        else:
            # Incremental: rows changed since the last COMPLETE sweep.
            if st["started"] is None:
                st["started"] = now
            since = st["mark"] or (now - timedelta(minutes=10))
        # Up to _ROLE_SYNC_PAGES pages per tick (the membership check is in memory; only
        # a genuinely missing role costs an API call), so a busy server cannot fall
        # further behind every tick.
        finished = False
        for _ in range(_ROLE_SYNC_PAGES):
            rows = await asyncio.to_thread(self._role_candidates, guild.id, rewards, since, st["cursor"])
            await self._grant_level_roles(guild, rows, rewards, l2.get("role_reward_mode") == "replace",
                                          bool(l2.get("role_reward_approval")))
            if len(rows) < level_roles.PAGE:
                finished = True
                break
            st["cursor"] = rows[-1][0]
        if not finished:
            return                      # continue from the cursor on the next tick
        st["cursor"] = 0
        if full:
            await asyncio.to_thread(self._clear_resync_flag, guild.id, flag)
            st["flag"] = None
        else:
            st["mark"], st["started"] = st["started"], None

    async def _grant_campaign_role(self, item: dict) -> None:
        guild = self.get_guild(item["guild_id"])
        note = None
        granted = False
        key = (item["campaign_id"], item["user_id"])
        if guild is None:
            _camp_role_backoff[key] = (time.monotonic() + 120, 0)
            return                                   # not ready: retry in 2 min
        member = guild.get_member(item["user_id"])
        if member is None:                           # not in the cache is not the same as "left"
            try:
                member = await guild.fetch_member(item["user_id"])
            except discord.NotFound:
                member = None
            except discord.HTTPException:
                _camp_role_backoff[key] = (time.monotonic() + 120, 0)
                return                               # Discord hiccup: try again later, don't close it out
        role = guild.get_role(item["role_id"])
        if member is None:
            note = "member left"
        elif role is None:
            note = "role deleted"
        elif not _reward_role_ok(role):
            note = "role not allowed"
        elif role in member.roles:
            note = "already had it"
        else:
            try:
                await member.add_roles(role, reason=f"Guildizer campaign reward: {item['campaign_title'][:60]}")
                granted = True
            except discord.Forbidden:
                # Permission / hierarchy problem: back off 10 min between tries and close it out after 5
                # (so a mis-ordered role can't be retried every 30 s forever or starve other members).
                fails = _camp_role_backoff.get(key, (0, 0))[1] + 1
                if fails < 5:
                    _camp_role_backoff[key] = (time.monotonic() + 600, fails)
                    return
                note = "could not grant (permission)"
                _camp_role_backoff.pop(key, None)
            except discord.HTTPException:
                # Discord hiccup (5xx / rate limit): retry later and do NOT count it as a failure
                fails = _camp_role_backoff.get(key, (0, 0))[1]
                _camp_role_backoff[key] = (time.monotonic() + 300, fails)
                return
        def _done():
            db = SessionLocal()
            try:
                campaign_roles.mark_done(db, item["sub_ids"], note)
                db.commit()
            finally:
                db.close()
                SessionLocal.remove()
        await asyncio.to_thread(_done)
        if granted:
            await asyncio.to_thread(role_policy.audit_grant, item["guild_id"], item["user_id"], item["username"],
                                    "campaign_grant", f"Campaign '{item['campaign_title'][:60]}': {role.name}")

    async def _drop_superseded(self, guild: discord.Guild, member, level, rewards) -> None:
        """'Replace' policy: remove lower reward ranks once a higher one is held."""
        # Only once the member truly HOLDS a top-tier reward role: if that grant was skipped
        # (privileged / deleted / above the bot) removing the lower rank would leave no rank.
        top_ids = level_roles.top_role_ids(level, rewards)
        if not any(r.id in top_ids for r in member.roles):
            return
        old = [r for r in (guild.get_role(rid) for rid in level_roles.superseded_role_ids(level, rewards))
               if r is not None and r in member.roles]
        if old:
            await governor.safe(member.remove_roles(*old, reason="Guildizer: replaced by a higher rank"),
                                what="level role replace")

    async def _grant_level_roles(self, guild: discord.Guild, rows, rewards, replace: bool = False,
                                 approval: bool = False) -> None:
        for uid, lvl in rows:
            member = guild.get_member(uid)
            if member is None:
                continue
            missing = []
            for rid in level_roles.due_role_ids(lvl, rewards):
                role = guild.get_role(rid)
                if role is not None and role not in member.roles and _reward_role_ok(role):
                    if approval:
                        await asyncio.to_thread(mod_approvals.hold_rank, guild.id, uid, str(member), role.id)
                        continue
                    missing.append(role)
            if missing:
                if await governor.safe(
                    member.add_roles(*missing, reason=f"Guildizer level {lvl} reward (sync)"),
                    what="level role sync",
                ):
                    await asyncio.to_thread(role_policy.audit_grant, guild.id, member.id, str(member), "level_grant",
                                            f"Level {lvl} (sync): " + ", ".join(str(getattr(r, "name", r.id)) for r in missing))
                await asyncio.sleep(0.5)
            if replace:
                await self._drop_superseded(guild, member, lvl, rewards)

    @staticmethod
    def _role_candidates(guild_id, rewards, since, after_user_id):
        db = SessionLocal()
        try:
            return level_roles.candidates(db, guild_id, rewards, since=since, after_user_id=after_user_id)
        finally:
            db.close()
            SessionLocal.remove()

    @staticmethod
    def _clear_resync_flag(guild_id, flag):
        from sqlalchemy.orm.attributes import flag_modified
        db = SessionLocal()
        try:
            row = db.get(GuildSettings, guild_id)
            if row is not None:
                extra = dict(row.extra or {})
                l2 = dict(extra.get("leveling2") or {})
                if l2.get("roles_resync_at") == flag:      # not re-flagged meanwhile
                    l2.pop("roles_resync_at", None)
                    extra["leveling2"] = l2
                    row.extra = extra
                    flag_modified(row, "extra")
                    db.commit()
        except Exception:  # noqa: BLE001
            db.rollback()
        finally:
            db.close()
            SessionLocal.remove()

    # --- custom-bot lifecycle: warn / pause / delete after Pro lapses ---------------
    @tasks.loop(hours=24)
    async def custom_bot_lifecycle_loop(self) -> None:
        """Daily. DRY RUN by default (CUSTOM_BOT_LIFECYCLE_DRY_RUN=1): logs what it
        would do and changes nothing. CUSTOM_BOT_LIFECYCLE_ENABLED=0 stops it. See
        backend/custom_bot_lifecycle.py. Blocking DB work, so a worker thread."""
        try:
            import custom_bot_lifecycle
            await asyncio.to_thread(custom_bot_lifecycle.run_tick)
        except Exception as exc:  # noqa: BLE001
            log.error("custom-bot lifecycle tick failed: %s", exc)

    @custom_bot_lifecycle_loop.before_loop
    async def _before_custom_bot_lifecycle(self) -> None:
        await self.wait_until_ready()

    # --- opt-in knowledge-source syncs (website / X / YouTube) ---------------------
    @tasks.loop(minutes=10)
    async def knowledge_sync_loop(self) -> None:
        """Every 10 minutes: sync at most 3 sources whose owner chose a schedule and
        whose time has come. Nothing is fetched for a source left on Manual. Kill
        switches: KNOWLEDGE_SOURCES_ENABLED=0 or KNOWLEDGE_SCHEDULED_SYNC_ENABLED=0.
        Blocking network + DB work, so it runs in a worker thread."""
        try:
            import kb_sources
            await asyncio.to_thread(kb_sources.run_scheduled_sync, 3)
        except Exception as exc:  # noqa: BLE001
            log.error("knowledge source sync failed: %s", exc)

    @knowledge_sync_loop.before_loop
    async def _before_knowledge_sync(self) -> None:
        await self.wait_until_ready()

    @tasks.loop(seconds=60)
    @_survives_errors
    async def process_mod_actions(self) -> None:
        work = await asyncio.to_thread(work_pulse.pending, "minute")
        rows = await asyncio.to_thread(self._fetch_due_mod_actions) if work["mod_actions"] else []
        for aid, gid, uid, action, reason in rows:
            if not serves(self, gid):
                continue
            guild = self.get_guild(gid)
            if guild is not None and action == "unban":
                try:
                    await guild.unban(discord.Object(id=uid),
                                      reason=f"Guildizer: tempban expired ({reason or 'no reason'})")
                    ok = True
                except discord.NotFound:
                    ok = True                      # already unbanned by hand
                except Exception as exc:  # noqa: BLE001
                    log.warning("tempban expiry unban failed guild=%s user=%s: %s", gid, uid, exc)
                    ok = False
                if not ok:
                    # Retry cap: try again 1, 5, 15 min later instead of leaving the
                    # member banned forever after one failed call; then give up loudly.
                    if not await asyncio.to_thread(self._retry_mod_action, aid):
                        continue
                    await self._escalate_type(
                        guild, "moderation",
                        f"A temporary ban couldn't be lifted automatically (user {uid}). "
                        "Check the bot's Ban Members permission and unban them by hand.",
                    )
                await asyncio.to_thread(
                    self._log, gid, "moderation", "unban" if ok else "unban_failed",
                    uid, None, None, "tempban expired" if ok else "tempban expired; automatic unban failed",
                )
            await asyncio.to_thread(self._mark_mod_action_done, aid)

        # "bot online" dot on the dashboard (guild_pulse); never blocks the loop's work
        await asyncio.to_thread(_record_heartbeat, self.custom_bot_id)

        # housekeeping: bounded rate maps + daily retention prune
        _sweep_rate_maps()
        if self.custom_bot_id is None:   # one identity owns the prune
            await asyncio.to_thread(prune_old_rows)

        # flush activity buffers (Phase 15)
        if _activity_buffer:
            items = [(gid, uid, entry[1], entry[0])
                     for (gid, uid), entry in _activity_buffer.items()]
            _activity_buffer.clear()
            await asyncio.to_thread(stats_runtime.flush_activity, items)
        if _daily_msg_buffer:
            pending = dict(_daily_msg_buffer)
            _daily_msg_buffer.clear()
            for gid, n in pending.items():
                await asyncio.to_thread(stats_runtime.bump_daily, gid, messages=n)

        # expired join-captcha challenges (kick/keep per config)
        served = [gd.id for gd in self.guilds if serves(self, gd.id)]
        expired = await asyncio.to_thread(verification.expired_rows, served) if work["verification"] else []
        for row in expired:
            guild = self.get_guild(row["guild_id"])
            if guild is None:
                continue
            vcfg = ((await asyncio.to_thread(self._load_moderation, guild.id)) or {}).get("verification") or {}
            member = guild.get_member(row["user_id"])
            if vcfg.get("auto_delete_on_timeout", True):
                await verification._delete_challenge_message(guild, row)
            if member is not None and vcfg.get("on_timeout", "kick") == "kick":
                if await governor.safe(member.kick(reason="Guildizer: verification timed out"),
                                       what="verification timeout kick"):
                    await asyncio.to_thread(self._log, guild.id, "verification", "kick",
                                            row["user_id"], row["username"], None,
                                            "verification timed out")
            else:
                await asyncio.to_thread(self._log, guild.id, "verification", "expired",
                                        row["user_id"], row["username"], None,
                                        "challenge expired (kept)")

    @process_mod_actions.before_loop
    async def _before_mod_actions(self) -> None:
        await self.wait_until_ready()

    # --- scheduled messages + polls (Phase 12) ---------------------------------
    @tasks.loop(seconds=60)
    @_survives_errors
    async def content_loop(self) -> None:
        served = [gd.id for gd in self.guilds if serves(self, gd.id)]
        work = await asyncio.to_thread(work_pulse.pending, "minute")   # one small query for all queues

        for item in (await asyncio.to_thread(content_runtime.due_messages, served) if work["messages"] else []):
            guild = self.get_guild(item["guild_id"])
            channel = guild.get_channel(int(item["channel_id"])) if guild else None
            sent = False
            why = "channel not found" if channel is None or not hasattr(channel, "send")                 else ("nothing to send" if not (item["content"] or item["embed"]) else None)
            if channel is not None and hasattr(channel, "send") and (item["content"] or item["embed"]):
                bot_key = self.custom_bot_id or 0
                embed = _build_scheduled_embed(item["embed"], guild, bot_key) if item["embed"] else None
                view = _link_buttons_view((item["embed"] or {}).get("buttons"))
                content = mentions.linkify(item["content"] or "", guild, bot_key, roles=False) or None
                kwargs = {"embed": embed}
                if view is not None:
                    kwargs["view"] = view
                sent = bool(await governor.safe(
                    channel.send(content, **kwargs),
                    what="scheduled message"))
                why = None if sent else "missing permission to post"
            await asyncio.to_thread(content_runtime.advance_schedule, item["id"], sent, why)
            if not sent and guild is not None:
                await self._escalate_type(
                    guild, "automation",
                    f"Scheduled message could not be sent (channel missing or no "
                    f"permission): “{(item['content'] or '')[:80]}”",
                )

        for item in (await asyncio.to_thread(content_runtime.polls_to_post, served) if work["polls"] else []):
            guild = self.get_guild(item["guild_id"])
            channel = guild.get_channel(int(item["channel_id"])) if guild else None
            message_id = None
            if channel is not None and hasattr(channel, "send"):
                try:
                    poll = discord.Poll(
                        question=item["question"],
                        duration=timedelta(hours=item["duration_hours"]),
                        multiple=item["multiselect"],
                    )
                    for ans in item["answers"]:
                        poll.add_answer(text=ans)
                    msg = await channel.send(poll=poll)
                    message_id = msg.id
                except (discord.HTTPException, AttributeError, TypeError):
                    log.exception("poll post failed for %s", item["id"])
            await asyncio.to_thread(content_runtime.mark_poll_posted, item["id"], message_id)

        for item in await asyncio.to_thread(digest_runtime.due_guilds, served):
            guild = self.get_guild(item["guild_id"])
            channel = guild.get_channel(item["channel_id"]) if guild else None
            if guild is None or channel is None or not hasattr(channel, "send"):
                await asyncio.to_thread(digest_runtime.mark_posted, item["guild_id"])
                continue
            label = item.get("label", "Daily")
            body = await asyncio.to_thread(
                digest_runtime.build_stats_text, guild.id, guild.name or "this server", label
            )
            if ai.is_configured():
                result = await asyncio.to_thread(
                    ai.complete,
                    f"Rewrite this Discord server {label.lower()} digest as a short, upbeat "
                    "community update. Keep ALL the numbers. Max 5 lines.",
                    body, 250, guild.id,
                )
                if result is not None and result.text:
                    await asyncio.to_thread(self._log_ai, guild.id, None, result)
                    body = result.text
            sent_ok = await governor.safe(channel.send(body[:1900]), what="daily digest")
            await asyncio.to_thread(digest_runtime.mark_posted, guild.id,
                                    None if sent_ok else "missing permission to post in the digest channel")

        # Campaign reward roles: grant once to every member with a verified submission.
        now_m = time.monotonic()
        for k in [k for k, (until, _) in _camp_role_backoff.items() if until < now_m - 3600]:
            _camp_role_backoff.pop(k, None)                       # forget old entries (bounded)
        skip = {k for k, (until, _) in _camp_role_backoff.items() if until > now_m}

        def _camp_pending():
            db = SessionLocal()
            try:
                return campaign_roles.pending(db, served, skip=skip)
            finally:
                db.close()
                SessionLocal.remove()
        for item in (await asyncio.to_thread(_camp_pending) if work["campaign_roles"] else []):
            await self._grant_campaign_role(item)

        # Weekly/monthly STAFF report -> the private mod-log channel only.
        for item in await asyncio.to_thread(staff_report.due_guilds, served):
            guild = self.get_guild(item["guild_id"])
            cfg = await asyncio.to_thread(self._load_moderation, item["guild_id"]) if guild else None
            ch_id = mod_log.channel_id(cfg or {})
            channel = guild.get_channel(int(ch_id)) if guild and ch_id else None
            if channel is not None and hasattr(channel, "send"):
                def _build(gid=guild.id, gname=guild.name or "this server", cad=item["cadence"], secs=item.get("sections") or staff_report.SECTIONS):
                    db = SessionLocal()
                    try:
                        return staff_report.build_report(db, gid, gname, cad, sections=secs)
                    finally:
                        db.close()
                        SessionLocal.remove()
                text = await asyncio.to_thread(_build)
                if not await governor.safe(channel.send(text[:1900]), what="staff report"):
                    continue          # couldn't post: leave it due so the next tick retries
            await asyncio.to_thread(staff_report.mark_sent, item["guild_id"], item["cadence"])

        for item in (await asyncio.to_thread(content_runtime.polls_to_finalize, served) if work["polls"] else []):
            results = None
            guild = self.get_guild(item["guild_id"])
            channel = guild.get_channel(int(item["channel_id"])) if guild else None
            if channel is not None and item["message_id"]:
                try:
                    msg = await channel.fetch_message(int(item["message_id"]))
                    if msg.poll is not None:
                        results = {a.text: a.vote_count for a in msg.poll.answers}
                except (discord.HTTPException, AttributeError):
                    pass
            await asyncio.to_thread(content_runtime.record_poll_results, item["id"], results)

        # Discord scheduled events (Phase 4 native): create / remind / cancel.
        for item in (await asyncio.to_thread(content_runtime.events_to_create, served) if work["events"] else []):
            guild = self.get_guild(item["guild_id"])
            if guild is None:
                continue
            event_id, error = await self._create_guild_event(guild, item)
            await asyncio.to_thread(content_runtime.mark_event_created,
                                    item["id"], event_id, error)
            if event_id is None:
                await self._escalate_type(
                    guild, "automation",
                    f"Scheduled event “{item['name'][:60]}” could not be created: {error}",
                )

        for item in (await asyncio.to_thread(content_runtime.events_to_remind, served) if work["events"] else []):
            guild = self.get_guild(item["guild_id"])
            channel = guild.get_channel(int(item["reminder_channel_id"])) if guild else None
            if channel is not None and hasattr(channel, "send"):
                ts = int(item["start_at"].replace(tzinfo=timezone.utc).timestamp())
                link = f"https://discord.com/events/{guild.id}/{item['discord_event_id']}"
                await governor.safe(
                    channel.send(f"📅 **{item['name']}** starts <t:{ts}:R> — <t:{ts}:f>\n{link}"),
                    what="event reminder",
                )
            await asyncio.to_thread(content_runtime.mark_event_reminded, item["id"])

        for item in (await asyncio.to_thread(content_runtime.events_to_delete, served) if work["events"] else []):
            guild = self.get_guild(item["guild_id"])
            if guild is not None:
                try:
                    ev = await guild.fetch_scheduled_event(int(item["discord_event_id"]))
                    await ev.delete(reason="Guildizer: cancelled from the dashboard")
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    pass   # already gone or no permission — forget it either way
            await asyncio.to_thread(content_runtime.mark_event_deleted, item["id"])

        if work["events"]:
            await asyncio.to_thread(content_runtime.finish_past_events, served)

    async def _create_guild_event(self, guild: discord.Guild, item: dict):
        """Create a Discord scheduled event from a dashboard row.
        Returns (discord_event_id | None, error | None)."""
        start = item["start_at"].replace(tzinfo=timezone.utc)
        if start <= datetime.now(timezone.utc):
            return None, "start time is in the past"
        end = item["end_at"].replace(tzinfo=timezone.utc) if item["end_at"] else None
        kwargs = {
            "name": item["name"][:100],
            "start_time": start,
            "privacy_level": discord.PrivacyLevel.guild_only,
            "reason": "Guildizer: scheduled from the dashboard",
        }
        if item["description"]:
            kwargs["description"] = item["description"][:1000]
        try:
            if item["entity_type"] in ("voice", "stage"):
                channel = guild.get_channel(int(item["channel_id"] or 0))
                if channel is None:
                    return None, "voice/stage channel not found"
                kwargs["entity_type"] = (discord.EntityType.voice
                                         if item["entity_type"] == "voice"
                                         else discord.EntityType.stage_instance)
                kwargs["channel"] = channel
                if end is not None:
                    kwargs["end_time"] = end
            else:
                kwargs["entity_type"] = discord.EntityType.external
                kwargs["location"] = (item["location"] or "TBA")[:100]
                kwargs["end_time"] = end or (start + timedelta(hours=1))
            ev = await guild.create_scheduled_event(**kwargs)
            return ev.id, None
        except discord.Forbidden:
            return None, "missing the Manage Events permission"
        except discord.HTTPException as exc:
            log.warning("event create rejected for guild %s: %s", guild.id, exc)
            return None, str(getattr(exc, "text", "") or exc)[:200]

    @content_loop.before_loop
    async def _before_content(self) -> None:
        await self.wait_until_ready()

    # --- sync DB writes/reads (run off the event loop via to_thread) ------------
    @staticmethod
    def _sync_all_guilds(guilds) -> None:
        db = SessionLocal()
        try:
            for dguild in guilds:
                # Commit per guild: one bad server must not undo the others.
                try:
                    guild_sync.full_sync(db, dguild)
                    db.commit()
                except Exception as exc:  # noqa: BLE001
                    db.rollback()
                    log.exception("[GS-900] Guild sync failed for %s", dguild.id)
                    guild_sync.record_failure(dguild.id, "GS-900", f"{type(exc).__name__}: {exc}")
            log.info("Synced %d guild(s) to DB.", len(guilds))
        except Exception:  # noqa: BLE001
            db.rollback()
            log.exception("Guild sync failed")
        finally:
            db.close()
            SessionLocal.remove()

    @staticmethod
    def _sync_one_guild(dguild) -> None:
        db = SessionLocal()
        try:
            guild_sync.full_sync(db, dguild)
            db.commit()
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            log.exception("[GS-900] Guild sync failed for %s", dguild.id)
            # Surface it on the dashboard too (separate session; the main one is dead).
            guild_sync.record_failure(dguild.id, "GS-900", f"{type(exc).__name__}: {exc}")
        finally:
            db.close()
            SessionLocal.remove()

    @staticmethod
    def _mark_left(guild_id, name=None) -> list:
        """Mark the official bot gone and queue owner alerts. Returns user ids to DM."""
        import removal_alerts
        db = SessionLocal()
        try:
            guild_sync.mark_bot_left(db, guild_id)
            to_dm = removal_alerts.record_removed(db, guild_id, name)
            db.commit()
            return to_dm
        except Exception:  # noqa: BLE001
            db.rollback()
            log.exception("mark_bot_left failed for %s", guild_id)
            return []
        finally:
            db.close()
            SessionLocal.remove()

    @staticmethod
    def _self_heal_settings(guild_ids) -> None:
        db = SessionLocal()
        try:
            c1 = settings_mod.self_heal_all(db, guild_ids)
            c2 = protection.self_heal(db, guild_ids)
            db.commit()
            if c1 or c2:
                log.info("Self-healed settings for %d / moderation for %d guild(s).", c1, c2)
        except Exception:  # noqa: BLE001
            db.rollback()
            log.exception("Settings self-heal failed")
        finally:
            db.close()
            SessionLocal.remove()

    @staticmethod
    def _load_member_settings(guild_id):
        db = SessionLocal()
        try:
            row = db.get(GuildSettings, guild_id)
            if row is None:
                return None
            return {
                "welcome_enabled": bool(row.welcome_enabled),
                "welcome_channel_id": row.welcome_channel_id,
                "welcome_message": row.welcome_message or "",
                "leave_enabled": bool(row.leave_enabled),
                "leave_channel_id": row.leave_channel_id,
                "leave_message": row.leave_message or "",
                "autorole_enabled": bool(row.autorole_enabled),
                "autorole_ids": list(row.autorole_ids or []),
                "welcome2": {**settings_mod.WELCOME2_DEFAULTS,
                             **((row.extra or {}).get("welcome2") or {})},
            }
        finally:
            db.close()
            SessionLocal.remove()

    @staticmethod
    def _load_moderation(guild_id):
        db = SessionLocal()
        try:
            return protection.load_snapshot(db, guild_id)
        finally:
            db.close()
            SessionLocal.remove()

    @staticmethod
    def _member_level(guild_id, user_id):
        """Current leveling level for a member (0 if unknown). Only called on a
        slow-mode would-be violation when a level exemption is configured."""
        db = SessionLocal()
        try:
            from models import Member
            m = db.get(Member, {"guild_id": guild_id, "user_id": user_id})
            return int(m.level or 0) if m else 0
        finally:
            db.close()
            SessionLocal.remove()

    @staticmethod
    def _load_auto_publish(guild_id):
        db = SessionLocal()
        try:
            row = db.get(GuildSettings, guild_id)
            if row is None:
                return None
            return {**settings_mod.AUTO_PUBLISH_DEFAULTS,
                    **((row.extra or {}).get("auto_publish") or {})}
        finally:
            db.close()
            SessionLocal.remove()

    async def _maybe_auto_publish(self, message: discord.Message) -> None:
        """Crosspost an announcement-channel message when configured. News
        channels are low-traffic, so the per-message config read is fine."""
        cfg = await asyncio.to_thread(self._load_auto_publish, message.guild.id)
        if not cfg or not cfg.get("enabled"):
            return
        wanted = [str(c) for c in (cfg.get("channel_ids") or [])]
        if wanted and str(message.channel.id) not in wanted:
            return
        if not _publish_budget_ok(message.channel.id):
            log.warning("auto-publish budget exhausted for channel %s (10/hour)",
                        message.channel.id)
            return
        await governor.safe(message.publish(), what="announcement auto-publish")

    @staticmethod
    def _load_leveling(guild_id):
        db = SessionLocal()
        try:
            row = db.get(GuildSettings, guild_id)
            if row is None:
                return None
            cfg = row.levels_to_dict()
            cfg["leveling2"] = {**settings_mod.LEVELING2_DEFAULTS,
                                **((row.extra or {}).get("leveling2") or {})}
            cfg["voice"] = {**settings_mod.VOICE_DEFAULTS,
                            **((row.extra or {}).get("voice") or {})}
            cfg["streaks"] = (row.extra or {}).get("streaks") or {}
            return cfg
        finally:
            db.close()
            SessionLocal.remove()

    @staticmethod
    def _do_award_xp(guild_id, user_id, username, cfg, avatar_hash=None):
        db = SessionLocal()
        try:
            res = leveling.award_message_xp(db, guild_id, user_id, username, cfg, avatar_hash)
            db.commit()
            return res
        except Exception:  # noqa: BLE001
            db.rollback()
            log.exception("award_message_xp failed for guild %s", guild_id)
            return None
        finally:
            db.close()
            SessionLocal.remove()

    @staticmethod
    def _rank_snapshot(guild_id, user_id):
        db = SessionLocal()
        try:
            m = db.get(Member, {"guild_id": guild_id, "user_id": user_id})
            if m is None:
                return None
            row = db.get(GuildSettings, guild_id)
            l2 = {**settings_mod.LEVELING2_DEFAULTS,
                  **((row.extra or {}).get("leveling2") or {})} if row else settings_mod.LEVELING2_DEFAULTS
            return {
                "xp": m.xp or 0, "level": m.level or 1,
                "rank": leveling.rank_of(db, guild_id, user_id),
                "style": l2.get("rank_card") or settings_mod.LEVELING2_DEFAULTS["rank_card"],
            }
        finally:
            db.close()
            SessionLocal.remove()

    @staticmethod
    def _top_snapshot(guild_id, limit=10):
        db = SessionLocal()
        try:
            return [(m.username or str(m.user_id), m.level or 1, m.xp or 0)
                    for m in leveling.top_members(db, guild_id, limit)]
        finally:
            db.close()
            SessionLocal.remove()

    @staticmethod
    def _xp_command_channels(guild_id):
        """Channel IDs (ints) where /rank and /leaderboard are allowed. Empty list
        = allowed everywhere (the default)."""
        db = SessionLocal()
        try:
            row = db.get(GuildSettings, guild_id)
            l2 = ((row.extra or {}).get("leveling2") or {}) if row else {}
            ids = l2.get("command_channel_ids") or []
            return [int(c) for c in ids if str(c).isdigit()]
        except Exception:  # noqa: BLE001
            return []
        finally:
            db.close()
            SessionLocal.remove()

    # --- assistant DB helpers -----------------------------------------------------
    @staticmethod
    def _add_reminder(guild_id, user_id, text, seconds):
        db = SessionLocal()
        try:
            r = assistant.add_reminder(db, guild_id, user_id, text, seconds)
            db.commit()
            return r.due_at
        finally:
            db.close()
            SessionLocal.remove()

    @staticmethod
    def _list_reminders(user_id):
        db = SessionLocal()
        try:
            return [(r.text, r.due_at) for r in assistant.list_reminders(db, user_id)]
        finally:
            db.close()
            SessionLocal.remove()

    @staticmethod
    def _fetch_due_reminders():
        db = SessionLocal()
        try:
            return [(r.id, r.user_id, r.text, r.guild_id) for r in assistant.due_reminders(db)]
        finally:
            db.close()
            SessionLocal.remove()

    @staticmethod
    def _mark_reminder_delivered(rid):
        db = SessionLocal()
        try:
            from models import Reminder
            r = db.get(Reminder, rid)
            if r is not None:
                r.delivered = True
                db.commit()
        finally:
            db.close()
            SessionLocal.remove()

    @staticmethod
    def _add_note(user_id, guild_id, content):
        db = SessionLocal()
        try:
            assistant.add_note(db, user_id, guild_id, content)
            db.commit()
        finally:
            db.close()
            SessionLocal.remove()

    @staticmethod
    def _list_notes(user_id):
        db = SessionLocal()
        try:
            return [(n.content, n.created_at) for n in assistant.list_notes(db, user_id)]
        finally:
            db.close()
            SessionLocal.remove()

    @staticmethod
    def _log_ai(guild_id, user_id, result):
        db = SessionLocal()
        try:
            assistant.log_ai_usage(db, guild_id, user_id, result.model,
                                   result.input_tokens, result.output_tokens)
            db.commit()
        finally:
            db.close()
            SessionLocal.remove()

    @staticmethod
    def _record_automod_warning(guild_id, user_id, username, detail):
        """Automod warning (moderator NULL). Returns the escalation dict
        ({"action", "minutes", "at", "reset"}) when a threshold/ladder step
        fires, else None. Legacy single-threshold escalations reset the count."""
        db = SessionLocal()
        try:
            snap = protection.load_snapshot(db, guild_id) or {}
            count, escalation = moderation_runtime.add_warning(
                db, guild_id, user_id, username, None, "automod", detail,
                snap.get("warnings") or {}, snap.get("warn_ladder") or {},
            )
            if escalation and escalation.get("reset"):
                moderation_runtime.clear_warnings(db, guild_id, user_id)
            db.commit()
            return escalation
        except Exception:  # noqa: BLE001
            db.rollback()
            log.exception("automod warning failed for guild %s", guild_id)
            return None
        finally:
            db.close()
            SessionLocal.remove()

    @staticmethod
    def _do_apply_penalty(guild_id, user_id, username, kind, key=None):
        db = SessionLocal()
        try:
            removed = leveling.apply_penalty(db, guild_id, user_id, username, kind, key)
            db.commit()
            return removed
        except Exception:  # noqa: BLE001
            db.rollback()
            log.exception("xp penalty failed for guild %s", guild_id)
            return 0
        finally:
            db.close()
            SessionLocal.remove()

    @staticmethod
    def _do_add_xp(guild_id, user_id, username, amount, reason):
        """Returns (leveled_up, new_level) or None on failure."""
        db = SessionLocal()
        try:
            _, leveled_up, new_level = leveling.add_xp(
                db, guild_id, user_id, amount, username, reason=reason)
            db.commit()
            return leveled_up, new_level
        except Exception:  # noqa: BLE001
            db.rollback()
            log.exception("add_xp failed for guild %s", guild_id)
            return None
        finally:
            db.close()
            SessionLocal.remove()

    @staticmethod
    def _fetch_due_mod_actions():
        db = SessionLocal()
        try:
            return [(a.id, a.guild_id, a.user_id, a.action, a.reason)
                    for a in moderation_runtime.due_actions(db)]
        finally:
            db.close()
            SessionLocal.remove()

    @staticmethod
    def _retry_mod_action(action_id) -> bool:
        db = SessionLocal()
        try:
            gave_up = moderation_runtime.retry_later(db, action_id)
            db.commit()
            return gave_up
        finally:
            db.close()
            SessionLocal.remove()

    @staticmethod
    def _mark_mod_action_done(action_id):
        db = SessionLocal()
        try:
            moderation_runtime.mark_done(db, action_id)
            db.commit()
        finally:
            db.close()
            SessionLocal.remove()

    @staticmethod
    def _log(guild_id, category, action, user_id=None, username=None, channel_id=None, detail=None, meta=None):
        db = SessionLocal()
        try:
            protection.log_event(
                db, guild_id, category, action,
                user_id=user_id, username=username, channel_id=channel_id, detail=detail, meta=meta,
            )
            db.commit()
        except Exception:  # noqa: BLE001
            db.rollback()
            log.exception("log_event failed for guild %s", guild_id)
        finally:
            db.close()
            SessionLocal.remove()


# ── Built-in slash commands (registered on EVERY bot identity's tree) ──────────
def attach_builtin_commands(client) -> None:
    """Register the built-in command set on a client's tree. White-label bots
    answer under their own name/avatar — same engine underneath."""
    mod_commands.attach_mod_commands(client)
    role_apps.attach_role_app_commands(client)
    temp_roles.attach_command(client)
    suggestions.attach_command(client)
    birthdays.attach_command(client)
    invite_tracking.attach_invite_command(client)
    stats_runtime.attach_wallet_commands(client)
    privacy_command.attach_privacy_command(client, after_delete=_forget_activity)

    async def _xp_channel_ok(interaction: discord.Interaction) -> bool:
        """Gate /rank & /leaderboard to the configured channels (empty = anywhere).
        Replies ephemerally pointing at the allowed channels when blocked."""
        try:
            allowed = await asyncio.to_thread(CoreMixin._xp_command_channels, interaction.guild.id)
        except Exception:  # noqa: BLE001
            return True
        if not allowed or interaction.channel_id in allowed:
            return True
        mentions = ", ".join(f"<#{c}>" for c in allowed)
        await interaction.response.send_message(
            f"Please use level commands in {mentions}.", ephemeral=True
        )
        return False

    @client.tree.command(name="ping", description="Check that the bot is alive.")
    async def ping(interaction: discord.Interaction) -> None:
        latency_ms = round(client.latency * 1000)
        name = client.user.name if client.user else "Bot"
        await interaction.response.send_message(
            f"🟢 {name} is online — {latency_ms}ms", ephemeral=True
        )

    @client.tree.command(name="rank", description="Show your XP and level.")
    async def rank(interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this in a server.", ephemeral=True)
            return
        if not await _xp_channel_ok(interaction):
            return
        snap = await asyncio.to_thread(
            CoreMixin._rank_snapshot, interaction.guild.id, interaction.user.id
        )
        if not snap:
            await interaction.response.send_message("You have no XP yet — start chatting!", ephemeral=True)
            return
        xp = snap["xp"]
        level = leveling.level_from_xp(xp)    # derived from XP so it can never disagree with it
        into_level = xp - leveling.xp_for_level(level)
        need = leveling.xp_for_level(level + 1) - leveling.xp_for_level(level)
        # Try an image rank card; fall back to text if Pillow/render unavailable.
        avatar_bytes = None
        try:
            avatar_bytes = await interaction.user.display_avatar.read()
        except Exception:  # noqa: BLE001
            avatar_bytes = None
        img = await asyncio.to_thread(
            rank_card.render,
            username=interaction.user.display_name, avatar_bytes=avatar_bytes,
            level=level, xp=xp, rank=snap["rank"],
            into_level=into_level, need_for_level=need, style=snap.get("style"),
        )
        if img:
            await interaction.response.send_message(
                file=discord.File(io.BytesIO(img), filename="rank.png"), ephemeral=True
            )
        else:
            await interaction.response.send_message(
                f"🏅 **Level {level}** · {xp} XP · rank #{snap['rank']}\n"
                f"{into_level}/{need} XP into this level.",
                ephemeral=True,
            )

    @client.tree.command(name="leaderboard", description="Show the top members by XP.")
    async def leaderboard(interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this in a server.", ephemeral=True)
            return
        if not await _xp_channel_ok(interaction):
            return
        rows = await asyncio.to_thread(CoreMixin._top_snapshot, interaction.guild.id, 10)
        if not rows:
            await interaction.response.send_message("No XP yet — start chatting!", ephemeral=True)
            return
        medals = ["🥇", "🥈", "🥉"]
        lines = [
            f"{medals[i] if i < 3 else f'**{i+1}.**'} {name} — level {lvl} ({xp} XP)"
            for i, (name, lvl, xp) in enumerate(rows)
        ]
        await interaction.response.send_message("🏆 **Leaderboard**\n" + "\n".join(lines))

    @client.tree.command(name="remind", description="Set a reminder. e.g. /remind 2h take a break")
    @app_commands.describe(when="When: 10m, 2h, 1d, 1h30m (a bare number = minutes)", text="What to remind you about")
    async def remind(interaction: discord.Interaction, when: str, text: str) -> None:
        seconds = assistant.parse_duration(when)
        if not seconds:
            await interaction.response.send_message(
                "I couldn't read that time. Try `10m`, `2h`, `1d`, or `1h30m`.", ephemeral=True
            )
            return
        gid = interaction.guild_id
        due = await asyncio.to_thread(
            CoreMixin._add_reminder, gid, interaction.user.id, text, seconds
        )
        when_str = f"<t:{assistant.utc_ts(due)}:R>" if hasattr(due, "timestamp") else "soon"
        await interaction.response.send_message(f"⏰ Okay! I'll remind you {when_str}: {text}", ephemeral=True)

    @client.tree.command(name="reminders", description="List your pending reminders.")
    async def reminders(interaction: discord.Interaction) -> None:
        rows = await asyncio.to_thread(CoreMixin._list_reminders, interaction.user.id)
        if not rows:
            await interaction.response.send_message("You have no pending reminders.", ephemeral=True)
            return
        lines = [f"• {text} — <t:{assistant.utc_ts(due)}:R>" for text, due in rows]
        await interaction.response.send_message("⏰ **Your reminders**\n" + "\n".join(lines), ephemeral=True)

    @client.tree.command(name="note", description="Save a personal note.")
    @app_commands.describe(text="The note to save")
    async def note(interaction: discord.Interaction, text: str) -> None:
        await asyncio.to_thread(CoreMixin._add_note, interaction.user.id, interaction.guild_id, text)
        await interaction.response.send_message("📝 Saved.", ephemeral=True)

    @client.tree.command(name="notes", description="List your saved notes.")
    async def notes(interaction: discord.Interaction) -> None:
        rows = await asyncio.to_thread(CoreMixin._list_notes, interaction.user.id)
        if not rows:
            await interaction.response.send_message("You have no notes yet.", ephemeral=True)
            return
        lines = [f"• {content}" for content, _ in rows]
        await interaction.response.send_message("📝 **Your notes**\n" + "\n".join(lines)[:1900], ephemeral=True)

    @client.tree.command(name="task", description="Add a personal task. e.g. /task ship the update")
    @app_commands.describe(text="The task")
    async def task(interaction: discord.Interaction, text: str) -> None:
        task_id = await asyncio.to_thread(
            CoreMixin._add_task, interaction.user.id, interaction.guild_id, text
        )
        await interaction.response.send_message(f"✅ Task [{task_id}] added: {text}", ephemeral=True)

    @client.tree.command(name="tasks", description="List your open tasks.")
    async def tasks_cmd(interaction: discord.Interaction) -> None:
        rows = await asyncio.to_thread(CoreMixin._list_tasks, interaction.user.id)
        if not rows:
            await interaction.response.send_message("No open tasks. 🎉", ephemeral=True)
            return
        lines = [f"• [{tid}] {text}" for tid, text in rows]
        await interaction.response.send_message(
            "🗒️ **Your open tasks**\n" + "\n".join(lines)[:1900]
            + "\nFinish one with /done <id>.", ephemeral=True,
        )

    @client.tree.command(name="done", description="Mark one of your tasks as done. e.g. /done 3")
    @app_commands.describe(task_id="The task number from /tasks")
    async def done(interaction: discord.Interaction, task_id: int) -> None:
        ok = await asyncio.to_thread(CoreMixin._complete_task, interaction.user.id, task_id)
        if ok:
            await interaction.response.send_message(f"✅ Task [{task_id}] done — nice.", ephemeral=True)
        else:
            await interaction.response.send_message(
                "I couldn't find that open task of yours — check /tasks.", ephemeral=True
            )

    @client.tree.command(name="ask", description="Ask the AI assistant a question.")
    @app_commands.describe(question="Your question")
    async def ask(interaction: discord.Interaction, question: str) -> None:
        if not ai.is_configured():
            await interaction.response.send_message(
                "🤖 The AI assistant isn't configured on this server yet.", ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        system, confident = None, True
        if interaction.guild_id:
            system, confident = await asyncio.to_thread(
                knowledge.grounded_with_confidence, interaction.guild_id, question)
        if system and not confident and interaction.guild is not None:
            await client._escalate_type(
                interaction.guild, "ai_kb",
                f"/ask had low KB confidence for {interaction.user.mention}: "
                f"“{question[:120]}”",
                user_id=interaction.user.id,
            )
        if system:
            result = await asyncio.to_thread(ai.complete, system, question, guild_id=interaction.guild_id)
        else:
            result = await asyncio.to_thread(ai.ask, question, guild_id=interaction.guild_id)
        if result is None:
            await interaction.followup.send("Sorry, I couldn't answer that right now.", ephemeral=True)
            return
        if system and knowledge.is_no_answer(result.text):
            # KB-grounded but the model signalled no answer — forward to the
            # mods and tell the asker professionally (ephemeral, so only they
            # see it).
            if interaction.guild is not None:
                await client._escalate_type(
                    interaction.guild, "ai_kb",
                    f"/ask {'hit conflicting KB sources' if knowledge.is_conflict(result.text) else 'had no KB answer'} for {interaction.user.mention}: "
                    f"“{question[:120]}”",
                    user_id=interaction.user.id,
                )
            await interaction.followup.send(
                "✅ I've passed your question along to the moderators — "
                "you'll get an answer shortly.", ephemeral=True)
            return
        await asyncio.to_thread(CoreMixin._log_ai, interaction.guild_id, interaction.user.id, result)
        for part in reply_split.split_reply(linkify_channels(interaction.guild, result.text)):
            await interaction.followup.send(part, ephemeral=True)
