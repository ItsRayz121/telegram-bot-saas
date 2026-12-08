"""Ticket system: button -> private support thread, transcript on close. Both lineages.

Phase 7: a panel can carry up to 5 ticket types (one button each, own intake
questions and support role); intake questions are asked in a form before the
thread opens; the opener gets the transcript by DM; inactive tickets close on
their own (kill switch TICKET_AUTO_CLOSE_ENABLED=0); closed tickets can be
deleted instead of archived, and the last 20 are listed in the dashboard.

Admins configure a panel in the dashboard (GuildSettings.extra["tickets"], no
migration needed) and queue it; the bot's 20s post loop publishes the panel
with a persistent Open button (DynamicItem — survives restarts). Clicking it
creates a private thread for the member, pings the support role into it, and
drops a Close button. Closing builds a text transcript, posts it to the
configured transcript channel, and locks + archives the thread.

Open tickets are tracked in extra["tickets"]["open"] keyed by thread id —
bounded by what's actually open, so no table is needed. Threads deleted by
hand are forgotten via on_raw_thread_delete.
"""
from __future__ import annotations

import asyncio
import io
import logging
import re
from datetime import datetime

import discord

import governor
import settings as settings_mod
from database import SessionLocal
from models import GuildSettings

log = logging.getLogger("guildizer.tickets")

ACCENT = 0x5865F2
TRANSCRIPT_MESSAGE_LIMIT = 500   # plenty for a support thread; noted when hit


def merged(extra: dict | None) -> dict:
    return {**settings_mod.TICKETS_DEFAULTS, **((extra or {}).get("tickets") or {})}


# ── storage helpers (sync — call via to_thread) ────────────────────────────────
def snapshot(guild_id: int) -> dict | None:
    db = SessionLocal()
    try:
        row = db.get(GuildSettings, guild_id)
        if row is None:
            return None
        return merged(row.extra)
    finally:
        db.close()
        SessionLocal.remove()


def _update(guild_id: int, patch: dict) -> None:
    db = SessionLocal()
    try:
        row = db.get(GuildSettings, guild_id)
        if row is None:
            return
        extra = dict(row.extra or {})
        extra["tickets"] = {**merged(row.extra), **patch}
        row.extra = extra
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
        log.exception("ticket settings update failed for guild %s", guild_id)
    finally:
        db.close()
        SessionLocal.remove()


def next_number(guild_id: int) -> int:
    """Reserve the next lifetime ticket number. Returns 0 on failure."""
    db = SessionLocal()
    try:
        row = db.get(GuildSettings, guild_id)
        if row is None:
            return 0
        cfg = merged(row.extra)
        number = int(cfg.get("counter") or 0) + 1
        extra = dict(row.extra or {})
        extra["tickets"] = {**cfg, "counter": number}
        row.extra = extra
        db.commit()
        return number
    except Exception:  # noqa: BLE001
        db.rollback()
        log.exception("next_number failed for guild %s", guild_id)
        return 0
    finally:
        db.close()
        SessionLocal.remove()


def record_open(guild_id: int, thread_id: int, user_id: int, username: str,
                number: int, topic: str = "", support_role_id: str | None = None) -> None:
    """Register a newly created ticket thread under its reserved number."""
    db = SessionLocal()
    try:
        row = db.get(GuildSettings, guild_id)
        if row is None:
            return
        cfg = merged(row.extra)
        open_map = dict(cfg.get("open") or {})
        open_map[str(thread_id)] = {
            "user_id": str(user_id),
            "username": username[:100],
            "number": number,
            "opened_at": datetime.utcnow().isoformat(),
            **({"topic": topic} if topic else {}),
            **({"support_role_id": support_role_id} if support_role_id else {}),
        }
        extra = dict(row.extra or {})
        extra["tickets"] = {**cfg, "open": open_map}
        row.extra = extra
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
        log.exception("record_open failed for guild %s", guild_id)
    finally:
        db.close()
        SessionLocal.remove()


def close_entry(guild_id: int, thread_id: int) -> dict | None:
    """Remove the open-ticket record for this thread; returns it (or None)."""
    db = SessionLocal()
    try:
        row = db.get(GuildSettings, guild_id)
        if row is None:
            return None
        cfg = merged(row.extra)
        open_map = dict(cfg.get("open") or {})
        entry = open_map.pop(str(thread_id), None)
        if entry is None:
            return None
        extra = dict(row.extra or {})
        extra["tickets"] = {**cfg, "open": open_map}
        row.extra = extra
        db.commit()
        return entry
    except Exception:  # noqa: BLE001
        db.rollback()
        log.exception("close_entry failed for guild %s", guild_id)
        return None
    finally:
        db.close()
        SessionLocal.remove()


def forget_thread(guild_id: int, thread_id: int) -> None:
    """A ticket thread was deleted out from under us — drop its record."""
    close_entry(guild_id, thread_id)


def mark_claimed(guild_id: int, thread_id: int, claimer_id: int, claimer_name: str) -> bool:
    """Record who claimed a ticket. Returns False if already claimed or unknown."""
    db = SessionLocal()
    try:
        row = db.get(GuildSettings, guild_id)
        if row is None:
            return False
        cfg = merged(row.extra)
        open_map = dict(cfg.get("open") or {})
        entry = open_map.get(str(thread_id))
        if entry is None or entry.get("claimed_by"):
            return False
        entry = {**entry, "claimed_by": str(claimer_id), "claimed_by_name": claimer_name[:100]}
        open_map[str(thread_id)] = entry
        extra = dict(row.extra or {})
        extra["tickets"] = {**cfg, "open": open_map}
        row.extra = extra
        db.commit()
        return True
    except Exception:  # noqa: BLE001
        db.rollback()
        log.exception("mark_claimed failed for guild %s", guild_id)
        return False
    finally:
        db.close()
        SessionLocal.remove()


def count_open_for(cfg: dict, user_id: int) -> int:
    return sum(1 for t in (cfg.get("open") or {}).values()
               if str(t.get("user_id")) == str(user_id))


def pending_panels() -> list[tuple[int, str]]:
    """(guild_id, "post"|"delete") for every queued ticket panel."""
    out: list[tuple[int, str]] = []
    db = SessionLocal()
    try:
        rows = (
            db.query(GuildSettings.guild_id, GuildSettings.extra)
            .filter(GuildSettings.extra.isnot(None))
            .all()
        )
        for gid, extra in rows:
            t = (extra or {}).get("tickets") or {}
            if t.get("needs_delete"):
                out.append((gid, "delete"))
            elif t.get("needs_post"):
                out.append((gid, "post"))
        return out
    finally:
        db.close()
        SessionLocal.remove()


def mark_panel_posted(guild_id: int, message_id: int) -> None:
    _update(guild_id, {"panel_message_id": str(message_id),
                       "needs_post": False, "post_error": None})


def mark_panel_failed(guild_id: int, error: str) -> None:
    _update(guild_id, {"needs_post": False, "post_error": error[:200]})


def mark_panel_deleted(guild_id: int) -> None:
    _update(guild_id, {"panel_message_id": None,
                       "needs_post": False, "needs_delete": False})


# ── ticket types (topics) and intake questions ─────────────────────────────────
MAX_TOPICS = 5
MAX_QUESTIONS = 5
RECENT_CLOSED_KEEP = 20
AUTO_CLOSE_EVERY = 600            # seconds between inactivity sweeps per bot
AUTO_CLOSE_MAX_TRIES = 3          # then the record is dropped (retry cap policy)


def auto_close_enabled() -> bool:
    import os
    return os.environ.get("TICKET_AUTO_CLOSE_ENABLED", "1").strip().lower() not in ("0", "false", "off", "no")


def topics_of(cfg: dict) -> list[dict]:
    """Ticket types shown as buttons on the panel. Empty = one default button."""
    out = []
    for t in (cfg.get("topics") or [])[:MAX_TOPICS]:
        if isinstance(t, dict) and str(t.get("label") or "").strip():
            out.append(t)
    return out


def topic_for(cfg: dict, key) -> dict:
    """The topic behind a button: matched by its stable id. key None = the
    default button. A type that was deleted falls back to the default."""
    if key is not None:
        for t in topics_of(cfg):
            if str(t.get("id")) == str(key):
                return t
    return {"label": "", "questions": cfg.get("questions") or [],
            "support_role_id": None}


def questions_of(topic: dict) -> list[str]:
    raw = topic.get("questions")
    if not isinstance(raw, list):
        return []
    return [str(q).strip()[:45] for q in raw if str(q).strip()][:MAX_QUESTIONS]


def record_closed(guild_id: int, entry: dict, closed_by: str, reason: str) -> None:
    """Keep a short 'recently closed' list for the dashboard (bounded)."""
    db = SessionLocal()
    try:
        row = db.get(GuildSettings, guild_id)
        if row is None:
            return
        cfg = merged(row.extra)
        recent = list(cfg.get("recent_closed") or [])
        recent.insert(0, {
            "number": entry.get("number"),
            "username": entry.get("username"),
            "topic": entry.get("topic") or "",
            "opened_at": entry.get("opened_at"),
            "closed_at": datetime.utcnow().isoformat(),
            "closed_by": str(closed_by)[:100],
            "reason": reason,
        })
        extra = dict(row.extra or {})
        extra["tickets"] = {**cfg, "recent_closed": recent[:RECENT_CLOSED_KEEP]}
        row.extra = extra
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
        log.exception("record_closed failed for guild %s", guild_id)
    finally:
        db.close()
        SessionLocal.remove()


def bump_close_attempt(guild_id: int, thread_id: int) -> int:
    """Count a failed auto-close; returns the new count (record dropped at the cap)."""
    db = SessionLocal()
    try:
        row = db.get(GuildSettings, guild_id)
        if row is None:
            return AUTO_CLOSE_MAX_TRIES
        cfg = merged(row.extra)
        open_map = dict(cfg.get("open") or {})
        entry = open_map.get(str(thread_id))
        if entry is None:
            return AUTO_CLOSE_MAX_TRIES
        tries = int(entry.get("close_tries") or 0) + 1
        if tries >= AUTO_CLOSE_MAX_TRIES:
            open_map.pop(str(thread_id), None)
        else:
            open_map[str(thread_id)] = {**entry, "close_tries": tries}
        extra = dict(row.extra or {})
        extra["tickets"] = {**cfg, "open": open_map}
        row.extra = extra
        db.commit()
        return tries
    except Exception:  # noqa: BLE001
        db.rollback()
        return AUTO_CLOSE_MAX_TRIES
    finally:
        db.close()
        SessionLocal.remove()


def auto_close_candidates() -> list[tuple[int, int, list[tuple[str, dict]]]]:
    """(guild_id, hours, [(thread_id, entry), ...]) for guilds with auto-close on."""
    out = []
    db = SessionLocal()
    try:
        rows = (db.query(GuildSettings.guild_id, GuildSettings.extra)
                .filter(GuildSettings.extra.isnot(None)).all())
        for gid, extra in rows:
            t = (extra or {}).get("tickets") or {}
            try:
                hours = max(0, min(720, int(t.get("auto_close_hours") or 0)))
            except (TypeError, ValueError):
                hours = 0
            if t.get("enabled") and hours > 0 and isinstance(t.get("open"), dict) and t["open"]:
                out.append((gid, hours, list(t["open"].items())))
        return out
    finally:
        db.close()
        SessionLocal.remove()


# ── permissions ────────────────────────────────────────────────────────────────
def _is_support(member: discord.Member, cfg: dict, entry: dict | None = None) -> bool:
    perms = getattr(member, "guild_permissions", None)
    if perms and (perms.administrator or perms.manage_guild or perms.manage_messages):
        return True
    role_ids = {str(cfg.get("support_role_id") or "")}
    if entry and entry.get("support_role_id"):
        role_ids.add(str(entry["support_role_id"]))
    role_ids.discard("")
    return any(str(r.id) in role_ids for r in getattr(member, "roles", []))


def _thread_name(number: int, member: discord.Member) -> str:
    base = re.sub(r"\s+", "-", member.display_name).strip("-") or "member"
    return f"ticket-{number:04d}-{base}"[:100]


# ── opening ────────────────────────────────────────────────────────────────────
async def _precheck(interaction: discord.Interaction):
    """Shared checks before opening. Returns cfg, or None after replying."""
    guild = interaction.guild
    member = interaction.user
    if guild is None or not isinstance(member, discord.Member):
        await interaction.response.send_message("Use this in a server.", ephemeral=True)
        return None
    cfg = await asyncio.to_thread(snapshot, guild.id)
    if not cfg or not cfg.get("enabled"):
        await interaction.response.send_message(
            "Tickets are currently disabled on this server.", ephemeral=True)
        return None
    max_open = max(1, int(cfg.get("max_open_per_member") or 1))
    if count_open_for(cfg, member.id) >= max_open:
        await interaction.response.send_message(
            "You already have an open ticket. Please use that one.", ephemeral=True)
        return None
    if not isinstance(interaction.channel, discord.TextChannel):
        await interaction.response.send_message(
            "Tickets can only be opened from a text channel.", ephemeral=True)
        return None
    return cfg


async def open_ticket(interaction: discord.Interaction, cfg: dict, topic: dict,
                      answers: list[tuple[str, str]]) -> None:
    """Create the private thread. The interaction must not be answered yet."""
    guild = interaction.guild
    member = interaction.user
    channel = interaction.channel
    await interaction.response.defer(ephemeral=True, thinking=True)
    # Reserve the number first so two quick clicks can't share one.
    number = await asyncio.to_thread(next_number, guild.id)
    if not number:
        await interaction.followup.send("Something went wrong. Please try again.", ephemeral=True)
        return
    try:
        thread = await channel.create_thread(
            name=_thread_name(number, member),
            type=discord.ChannelType.private_thread,
            invitable=False,
            reason=f"Ticket #{number} for {member}",
        )
    except discord.Forbidden:
        await interaction.followup.send(
            "I can't create private threads here. An admin should grant me "
            "**Create Private Threads** in this channel.", ephemeral=True)
        return
    except discord.HTTPException as exc:
        log.warning("ticket thread create failed for guild %s: %s", guild.id, exc)
        await interaction.followup.send(
            "Discord wouldn't let me open a thread just now. Please try again shortly.",
            ephemeral=True)
        return

    topic_label = str(topic.get("label") or "").strip()[:80]
    topic_role = topic.get("support_role_id")
    await asyncio.to_thread(record_open, guild.id, thread.id, member.id,
                            str(member), number, topic_label,
                            str(topic_role) if topic_role and str(topic_role).isdigit() else None)
    rid = topic_role if topic_role and str(topic_role).isdigit() else cfg.get("support_role_id")
    support_ping = f" <@&{int(rid)}>" if rid and str(rid).isdigit() else ""

    embed = discord.Embed(
        title=f"Ticket #{number:04d}" + (f" · {topic_label}" if topic_label else ""),
        description=(str(cfg.get("welcome_message") or "").strip()[:1500]
                     or "A staff member will be with you shortly."),
        colour=ACCENT,
    )
    for question, answer in answers:
        embed.add_field(name=question[:256], value=(answer or "-")[:700], inline=False)  # 5x700 + 1500 < 6000
    embed.set_footer(text="Close the ticket when you're done.")
    view = discord.ui.View(timeout=None)
    view.add_item(TicketClaimButton(guild.id))
    view.add_item(TicketCloseButton(guild.id))
    # Mentioning the support role pulls its members into the private thread.
    await governor.safe(thread.send(
        f"{member.mention}{support_ping}", embed=embed, view=view,
        allowed_mentions=discord.AllowedMentions(users=True, roles=True),
    ), what="ticket opening message")

    # Staff alert: a separate notice so admins see it outside the thread.
    alert_id = cfg.get("alert_channel_id")
    alert_ch = guild.get_channel(int(alert_id)) if alert_id and str(alert_id).isdigit() else None
    if alert_ch is not None and hasattr(alert_ch, "send"):
        alert = discord.Embed(
            title=f"New ticket #{number:04d}" + (f" · {topic_label}" if topic_label else ""),
            description=f"{member.mention} opened a support ticket.\nJump in: {thread.mention}",
            colour=ACCENT,
        )
        await governor.safe(alert_ch.send(
            content=support_ping.strip() or None, embed=alert,
            allowed_mentions=discord.AllowedMentions(roles=True),
        ), what="ticket staff alert")

    await interaction.followup.send(f"Your ticket is open: {thread.mention}", ephemeral=True)


class TicketIntakeModal(discord.ui.Modal):
    """The intake questions, asked before the thread is created."""

    def __init__(self, cfg: dict, topic: dict, questions: list[str]) -> None:
        title = (f"Ticket: {topic.get('label')}" if topic.get("label") else "Open a ticket")[:45]
        super().__init__(title=title, timeout=600)
        self.cfg, self.topic = cfg, topic
        self.inputs = []
        for q in questions:
            field = discord.ui.TextInput(label=q[:45], style=discord.TextStyle.paragraph,
                                         required=True, max_length=700)
            self.add_item(field)
            self.inputs.append(field)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        # Re-check: the member may have opened another ticket while typing.
        cfg = await asyncio.to_thread(snapshot, interaction.guild.id) if interaction.guild else None
        if not cfg or not cfg.get("enabled"):
            await interaction.response.send_message(
                "Tickets are currently disabled on this server.", ephemeral=True)
            return
        if count_open_for(cfg, interaction.user.id) >= max(1, int(cfg.get("max_open_per_member") or 1)):
            await interaction.response.send_message(
                "You already have an open ticket. Please use that one.", ephemeral=True)
            return
        answers = [(f.label, str(f.value or "").strip()) for f in self.inputs]
        await open_ticket(interaction, cfg, self.topic, answers)


# ── persistent buttons ─────────────────────────────────────────────────────────
class TicketOpenButton(discord.ui.DynamicItem[discord.ui.Button],
                       template=r"gz:ticket:(?P<gid>\d+)(?::(?P<t>\d))?"):
    def __init__(self, gid: int, label: str = "Open a ticket", topic: int | None = None) -> None:
        self.gid = gid
        self.topic = topic
        super().__init__(discord.ui.Button(
            label=label[:80], style=discord.ButtonStyle.primary,
            custom_id=f"gz:ticket:{gid}" + (f":{topic}" if topic is not None else ""),
        ))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["gid"]), topic=int(match["t"]) if match["t"] else None)

    async def callback(self, interaction: discord.Interaction) -> None:
        cfg = await _precheck(interaction)
        if cfg is None:
            return
        topic = topic_for(cfg, self.topic)
        questions = questions_of(topic)
        if questions:
            await interaction.response.send_modal(TicketIntakeModal(cfg, topic, questions))
            return
        await open_ticket(interaction, cfg, topic, [])


class TicketClaimButton(discord.ui.DynamicItem[discord.ui.Button],
                        template=r"gz:tclaim:(?P<gid>\d+)"):
    """Lets support staff claim a ticket so everyone sees who's handling it."""
    def __init__(self, gid: int) -> None:
        self.gid = gid
        super().__init__(discord.ui.Button(
            label="Claim", style=discord.ButtonStyle.success,
            custom_id=f"gz:tclaim:{gid}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["gid"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        member = interaction.user
        thread = interaction.channel
        if guild is None or not isinstance(member, discord.Member) \
                or not isinstance(thread, discord.Thread):
            await interaction.response.send_message("Use this inside a ticket.", ephemeral=True)
            return
        cfg = await asyncio.to_thread(snapshot, guild.id) or {}
        entry = (cfg.get("open") or {}).get(str(thread.id))
        if not _is_support(member, cfg, entry):
            await interaction.response.send_message(
                "Only support staff can claim tickets.", ephemeral=True)
            return
        if entry and entry.get("claimed_by"):
            await interaction.response.send_message(
                f"Already claimed by {entry.get('claimed_by_name') or 'a staff member'}.",
                ephemeral=True)
            return
        ok = await asyncio.to_thread(mark_claimed, guild.id, thread.id, member.id, str(member))
        if not ok:
            await interaction.response.send_message(
                "Couldn't claim this ticket. It may already be claimed or closed.", ephemeral=True)
            return
        await interaction.response.send_message(f"{member.mention} is handling this ticket.")


class TicketCloseButton(discord.ui.DynamicItem[discord.ui.Button],
                        template=r"gz:tclose:(?P<gid>\d+)"):
    def __init__(self, gid: int) -> None:
        self.gid = gid
        super().__init__(discord.ui.Button(
            label="Close ticket", style=discord.ButtonStyle.secondary,
            custom_id=f"gz:tclose:{gid}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["gid"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        member = interaction.user
        thread = interaction.channel
        if guild is None or not isinstance(member, discord.Member) \
                or not isinstance(thread, discord.Thread):
            await interaction.response.send_message("Use this inside a ticket.", ephemeral=True)
            return
        cfg = await asyncio.to_thread(snapshot, guild.id) or {}
        entry = (cfg.get("open") or {}).get(str(thread.id))
        if entry is None:
            await interaction.response.send_message(
                "This thread isn't an open ticket.", ephemeral=True)
            return
        is_opener = str(entry.get("user_id")) == str(member.id)
        if not is_opener and not _is_support(member, cfg, entry):
            await interaction.response.send_message(
                "Only the ticket opener or support staff can close this.", ephemeral=True)
            return
        await interaction.response.defer()   # transcript can take a moment
        try:
            await interaction.followup.send(f"Ticket closed by {member.mention}.")
        except discord.HTTPException:
            pass
        await close_ticket(guild, thread, entry, cfg, closed_by=member, reason="closed")


# ── closing (button and auto-close) ────────────────────────────────────────────
async def _transcript_bytes(guild, thread, entry, closed_by) -> bytes:
    lines = [
        f"Transcript of {thread.name} ({guild.name})",
        f"Opened by: {entry.get('username') or entry.get('user_id')} "
        f"at {entry.get('opened_at') or 'unknown'}",
        f"Closed by: {closed_by} at {datetime.utcnow().isoformat()}",
        "-" * 60,
    ]
    count = 0
    try:
        async for msg in thread.history(limit=TRANSCRIPT_MESSAGE_LIMIT, oldest_first=True):
            stamp = msg.created_at.strftime("%Y-%m-%d %H:%M")
            body = msg.content or ""
            for emb in msg.embeds:
                for f in emb.fields:
                    body += ("\n" if body else "") + f"{f.name}: {f.value}"
            for att in msg.attachments:
                body += ("\n" if body else "") + f"[attachment] {att.url}"
            lines.append(f"[{stamp}] {msg.author}: {body}")
            count += 1
    except discord.HTTPException as exc:
        lines.append(f"[transcript truncated: {exc}]")
    if count >= TRANSCRIPT_MESSAGE_LIMIT:
        lines.append(f"[only the first {TRANSCRIPT_MESSAGE_LIMIT} messages are included]")
    return "\n".join(lines).encode("utf-8")


async def close_ticket(guild: discord.Guild, thread: discord.Thread, entry: dict, cfg: dict,
                       *, closed_by, reason: str) -> None:
    """Forget the ticket, send transcripts, then archive (or delete) the thread."""
    if await asyncio.to_thread(close_entry, guild.id, thread.id) is None:
        return                                     # someone else closed it meanwhile
    await asyncio.to_thread(record_closed, guild.id, entry, str(closed_by), reason)
    number = int(entry.get("number") or 0)
    want_channel = cfg.get("transcript_channel_id")
    want_dm = cfg.get("dm_transcript", True)
    data = await _transcript_bytes(guild, thread, entry, closed_by) if (want_channel or want_dm) else b""

    channel = guild.get_channel(int(want_channel)) if want_channel and str(want_channel).isdigit() else None
    if channel is not None and hasattr(channel, "send"):
        await governor.safe(channel.send(
            f"Transcript for **ticket #{number:04d}** "
            f"(opened by {entry.get('username') or 'unknown'}, closed by {closed_by})",
            file=discord.File(io.BytesIO(data), filename=f"{thread.name}.txt"),
        ), what="ticket transcript")

    if want_dm and entry.get("user_id") and str(entry["user_id"]).isdigit():
        opener = guild.get_member(int(entry["user_id"]))
        if opener is not None:
            note = ("closed after a period of inactivity" if reason == "inactive" else "closed")
            await governor.safe(opener.send(
                f"Your ticket **#{number:04d}** in **{guild.name}** was {note}. "
                "A copy of the conversation is attached.",
                file=discord.File(io.BytesIO(data), filename=f"{thread.name}.txt"),
            ), what="ticket transcript DM")

    if cfg.get("delete_on_close"):
        try:
            await thread.delete()
            return
        except discord.HTTPException as exc:      # no Manage Threads: archive instead
            log.info("ticket thread delete failed in guild %s: %s", guild.id, exc)
    await governor.safe(thread.edit(archived=True, locked=True), what="archive ticket thread")


_last_sweep: dict[int, float] = {}


def _last_activity(thread, entry: dict) -> datetime | None:
    if getattr(thread, "last_message_id", None):
        return discord.utils.snowflake_time(thread.last_message_id).replace(tzinfo=None)
    try:
        return datetime.fromisoformat(entry.get("opened_at"))
    except (TypeError, ValueError):
        return None


async def auto_close_inactive(bot, now: float | None = None) -> int:
    """Close tickets with no messages for `auto_close_hours`. Every 10 min per bot."""
    import time
    from bot_core import serves   # local import — bot_core imports this module

    if not auto_close_enabled():
        return 0
    now = time.monotonic() if now is None else now
    key = id(bot)
    if now - _last_sweep.get(key, -AUTO_CLOSE_EVERY) < AUTO_CLOSE_EVERY:
        return 0
    _last_sweep[key] = now
    closed = 0
    for gid, hours, items in await asyncio.to_thread(auto_close_candidates):
        if not serves(bot, gid):
            continue
        guild = bot.get_guild(gid)
        if guild is None:
            continue
        cfg = await asyncio.to_thread(snapshot, gid) or {}
        for tid, entry in items:
            thread = guild.get_thread(int(tid))
            if thread is None:
                try:
                    thread = await guild.fetch_channel(int(tid))
                except discord.NotFound:
                    await asyncio.to_thread(forget_thread, gid, int(tid))
                    continue
                except discord.HTTPException:
                    await asyncio.to_thread(bump_close_attempt, gid, int(tid))
                    continue
            last = _last_activity(thread, entry)
            if last is None or (datetime.utcnow() - last).total_seconds() < hours * 3600:
                continue
            await governor.safe(thread.send(
                f"Closing this ticket: no messages for {hours} hours."), what="ticket auto-close note")
            await close_ticket(guild, thread, entry, cfg, closed_by="auto-close", reason="inactive")
            closed += 1
    return closed


# ── panel posting (called from the bot's 20s post loop) ────────────────────────
async def _delete_panel(guild: discord.Guild, cfg: dict) -> None:
    ch_id, msg_id = cfg.get("panel_channel_id"), cfg.get("panel_message_id")
    if ch_id and msg_id:
        channel = guild.get_channel(int(ch_id))
        if channel is not None:
            try:
                old = await channel.fetch_message(int(msg_id))
                await old.delete()
            except Exception:  # noqa: BLE001 — already gone is fine
                pass


async def process_pending(bot) -> None:
    """Publish/remove queued ticket panels for every guild this bot serves."""
    from bot_core import serves   # local import — bot_core imports this module

    for gid, action in await asyncio.to_thread(pending_panels):
        if not serves(bot, gid):
            continue
        guild = bot.get_guild(gid)
        cfg = await asyncio.to_thread(snapshot, gid)
        if guild is None or cfg is None:
            continue
        if action == "delete":
            await _delete_panel(guild, cfg)
            await asyncio.to_thread(mark_panel_deleted, gid)
            continue

        channel = guild.get_channel(int(cfg["panel_channel_id"])) \
            if cfg.get("panel_channel_id") else None
        if channel is None or not hasattr(channel, "send"):
            await asyncio.to_thread(mark_panel_failed, gid, "channel not found")
            continue

        await _delete_panel(guild, cfg)   # re-post replaces the old panel
        embed = discord.Embed(
            title=(cfg.get("panel_title") or "Need help?")[:256],
            description=(cfg.get("panel_message") or "")[:2000] or None,
            color=ACCENT,
        )
        view = discord.ui.View(timeout=None)
        topics = topics_of(cfg)
        if topics:
            for i, t in enumerate(topics):
                view.add_item(TicketOpenButton(gid, label=str(t["label"]),
                                               topic=int(t.get("id") or i + 1)))
        else:
            view.add_item(TicketOpenButton(gid, label=str(cfg.get("button_label") or "Open a ticket")))
        try:
            msg = await channel.send(embed=embed, view=view)
            await asyncio.to_thread(mark_panel_posted, gid, msg.id)
            log.info("Posted ticket panel for guild %s", gid)
        except discord.Forbidden:
            await asyncio.to_thread(mark_panel_failed, gid, "missing permission to post")
        except discord.HTTPException as exc:
            await asyncio.to_thread(mark_panel_failed, gid, str(exc))
