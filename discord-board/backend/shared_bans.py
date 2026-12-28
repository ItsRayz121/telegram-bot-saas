"""Shared ban list: a permanent ban in one of an owner's servers applies in all of them.

Each server opts in with ModerationSettings.extra["shared_bans"]["enabled"] (off by
default). Only servers with the same Discord owner that opted in take part, whether the
official bot or a custom bot serves them.

Every ban counts, whoever made it: /ban, the dashboard, AutoMod, or Discord's own menu.
Not shared: temporary bans, a ban that was undone within seconds, bots, and anything past
BURST_LIMIT (a compromised admin must not empty the owner's other servers).

Kill switch: SHARED_BANS_ENABLED=0.
"""
from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from datetime import datetime, timedelta

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import discord

import discord_api
import moderation_runtime
import protection
import role_policy
import team_direct
from database import SessionLocal
from models import Guild, ModerationSettings, Role, ScheduledModAction, SharedBan

log = logging.getLogger(__name__)

# How long to wait before reading a ban, so a tempban has its expiry row and a
# ban-and-unban (used to wipe messages) is already undone.
SETTLE_SECONDS = 4
PAUSE_SECONDS = 0.3
BURST_LIMIT, BURST_MINUTES = 20, 10
REASON = "Shared ban list"
_paused: dict[int, float] = {}  # guild -> when "sharing paused" was last logged


def enabled() -> bool:
    return os.environ.get("SHARED_BANS_ENABLED", "1").strip().lower() not in ("0", "off", "false", "no")


def _db(fn, *args):
    """Run fn(db, *args) in its own session; commit on success."""
    db = SessionLocal()
    try:
        out = fn(db, *args)
        db.commit()
        return out
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
        SessionLocal.remove()


def is_on(db, guild) -> bool:
    if guild is None or not guild.owner_id or not guild.is_served:
        return False
    row = db.get(ModerationSettings, guild.id)
    return bool(((row.extra if row else None) or {}).get("shared_bans", {}).get("enabled"))


def members(db, owner_id: int) -> list[Guild]:
    """The owner's opted-in servers."""
    if not owner_id:
        return []
    return [gd for gd in db.query(Guild).filter(Guild.owner_id == owner_id).all() if is_on(db, gd)]


def find(db, owner_id: int, user_id: int) -> SharedBan | None:
    return (db.query(SharedBan)
            .filter_by(owner_id=owner_id, user_id=user_id, lifted_at=None).first())


def _burst(db, guild_id: int) -> int:
    since = datetime.utcnow() - timedelta(minutes=BURST_MINUTES)
    return (db.query(SharedBan)
            .filter(SharedBan.source_guild_id == guild_id, SharedBan.created_at > since).count())


def add(db, owner_id: int, user_id: int, name: str = "", reason: str = "", source_guild_id: int | None = None):
    """Put someone on the list. Returns (row or None, is_new). Commits. The caller
    then runs ban_everywhere(row.id) off the event loop."""
    from sqlalchemy.exc import IntegrityError
    row = db.query(SharedBan).filter_by(owner_id=owner_id, user_id=user_id).first()
    if row and row.lifted_at is None:
        return row, False
    if source_guild_id:
        if _burst(db, source_guild_id) >= BURST_LIMIT:
            if time.time() - _paused.get(source_guild_id, 0) > BURST_MINUTES * 60:
                _paused[source_guild_id] = time.time()
                protection.log_event(
                    db, source_guild_id, "shared_ban", "paused", user_id=user_id, username=name,
                    detail=f"More than {BURST_LIMIT} bans in {BURST_MINUTES} minutes: not shared with your other servers.")
                db.commit()
            return None, False
    if row is None:
        row = SharedBan(owner_id=owner_id, user_id=user_id)
        db.add(row)
    row.lifted_at = None
    row.created_at = datetime.utcnow()
    row.username = (name or "")[:120]
    row.reason = (reason or "")[:300]
    row.source_guild_id = source_guild_id
    row.applied_guilds = []
    try:
        db.commit()
    except IntegrityError:  # two servers banned the same person at the same moment
        db.rollback()
        return find(db, owner_id, user_id), False
    return row, True


def lift(db, row: SharedBan) -> None:
    """Take someone off the list. The caller then runs unban_everywhere(row.id)."""
    row.lifted_at = datetime.utcnow()
    db.commit()


# --- bot events ---------------------------------------------------------------

def _share(db, guild_id: int, user_id: int, name: str, reason: str):
    gd = db.get(Guild, guild_id)
    if not is_on(db, gd):
        return None
    pending = (db.query(ScheduledModAction)
               .filter_by(guild_id=guild_id, user_id=user_id, action="unban", done=False).first())
    if pending is not None:  # temporary ban
        return None
    row, is_new = add(db, gd.owner_id, user_id, name, reason, guild_id)
    return row.id if row and is_new else None


async def on_ban(guild: discord.Guild, user) -> None:
    import discord
    if not enabled() or getattr(user, "bot", False):
        return
    if not await asyncio.to_thread(_db, lambda db: is_on(db, db.get(Guild, guild.id))):
        return
    await asyncio.sleep(SETTLE_SECONDS)
    reason = ""
    try:
        reason = (await guild.fetch_ban(user)).reason or ""
    except discord.NotFound:
        return  # already undone
    except discord.HTTPException:
        pass  # can't read the reason: share without it
    if reason.startswith(REASON):
        return
    row_id = await asyncio.to_thread(_db, _share, guild.id, user.id, str(user), reason)
    if row_id:
        await asyncio.to_thread(ban_everywhere, row_id)


async def on_unban(guild: discord.Guild, user) -> None:
    if not enabled():
        return

    def work(db):
        gd = db.get(Guild, guild.id)
        row = find(db, gd.owner_id, user.id) if is_on(db, gd) else None
        if row is None:
            return None
        lift(db, row)
        return row.id
    row_id = await asyncio.to_thread(_db, work)
    if row_id:
        await asyncio.to_thread(unban_everywhere, row_id)


async def enforce_join(member: discord.Member) -> bool:
    """Ban a joining member who is on the list. True = banned."""
    import discord
    if not enabled():
        return False

    def lookup(db):
        gd = db.get(Guild, member.guild.id)
        row = find(db, gd.owner_id, member.id) if is_on(db, gd) else None
        return (row.id, row.reason or "") if row else None
    found = await asyncio.to_thread(_db, lookup)
    if not found:
        return False
    try:
        await member.ban(reason=f"{REASON}: {found[1]}"[:400], delete_message_days=0)
    except discord.HTTPException as exc:
        log.warning("shared ban on join failed in %s: %s", member.guild.id, exc)
        return False
    await asyncio.to_thread(_db, _mark_applied, found[0], member.guild.id, str(member), "Banned on join. ")
    return True


# --- reaching the other servers (blocking; never on the event loop) ------------

def in_background(fn, row_id: int) -> None:
    """For API requests: answer now, do the Discord calls in a thread."""
    def work():
        try:
            fn(row_id)
        except Exception:  # noqa: BLE001
            log.exception("%s failed", fn.__name__)
    threading.Thread(target=work, name="shared-bans", daemon=True).start()


def _mark_applied(db, row_id: int, guild_id: int, name: str = "", note: str = "") -> None:
    row = db.get(SharedBan, row_id)
    if row is None:
        return
    # A temporary ban here would otherwise end on time and lift the shared ban everywhere.
    moderation_runtime.cancel_unban(db, guild_id, row.user_id)
    if str(guild_id) not in (row.applied_guilds or []):
        row.applied_guilds = [*(row.applied_guilds or []), str(guild_id)]
    protection.log_event(db, guild_id, "shared_ban", "ban", user_id=row.user_id,
                         username=name or row.username,
                         detail=f"{note}On your shared ban list. {row.reason or ''}".strip())


def _is_staff(db, guild: Guild, user_id: int, token) -> bool:
    """A ban elsewhere must not remove this server's own staff."""
    if user_id == guild.owner_id:
        return True
    member = discord_api.get_member(guild.id, user_id, token)
    if member is None:
        return False
    held = {str(r) for r in member.get("roles") or []}
    roles = db.query(Role).filter(Role.guild_id == guild.id).all()
    return any(str(r.id) in held and role_policy.dangerous_perms(r.permissions) for r in roles)


def ban_everywhere(row_id: int) -> None:
    def work(db):
        row = db.get(SharedBan, row_id)
        if row is None:
            return
        for gd in members(db, row.owner_id):
            if gd.id == row.source_guild_id:
                continue
            db.refresh(row)
            if row.lifted_at is not None:  # unbanned while we were still going
                return
            try:
                token = team_direct.bot_token_for(db, gd)
                if not token:
                    continue
                if _is_staff(db, gd, row.user_id, token):
                    protection.log_event(db, gd.id, "shared_ban", "skipped_staff", user_id=row.user_id,
                                         username=row.username, detail="On your shared ban list, but staff here. Not banned.")
                else:
                    discord_api.ban_member(gd.id, row.user_id, f"{REASON}: {row.reason or ''}"[:400], token=token)
                    _mark_applied(db, row_id, gd.id)
            except Exception as exc:  # noqa: BLE001 - caught on join instead
                log.info("shared ban not applied in %s: %s", gd.id, exc)
            db.commit()
            time.sleep(PAUSE_SECONDS)
    _db(work)


def unban_everywhere(row_id: int) -> None:
    def work(db):
        row = db.get(SharedBan, row_id)
        if row is None:
            return
        ids = {int(x) for x in row.applied_guilds or []} | ({row.source_guild_id} - {None})
        for gd in db.query(Guild).filter(Guild.id.in_(ids), Guild.owner_id == row.owner_id).all():
            db.refresh(row)
            if row.lifted_at is None:  # banned again meanwhile
                return
            try:
                token = team_direct.bot_token_for(db, gd)
                if token:
                    discord_api.unban_member(gd.id, row.user_id, "Removed from the shared ban list", token)
            except Exception as exc:  # noqa: BLE001
                log.info("shared unban not applied in %s: %s", gd.id, exc)
            time.sleep(PAUSE_SECONDS)
    _db(work)
