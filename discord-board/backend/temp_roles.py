"""Temporary roles: /temprole gives a role and the bot takes it back when the time is up.
The birthday role uses the same table. Official and custom bots.

Kill switch: TEMP_ROLES_ENABLED=0 stops new ones. Roles already given are still taken
back, because leaving them on is the unsafe side.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta

import requests

import discord_api
import retry_policy as rp
from database import SessionLocal
from models import Guild, TempRole
from team_direct import bot_token_for

log = logging.getLogger(__name__)

MIN_SECONDS, MAX_SECONDS = 60, 365 * 86400


def enabled() -> bool:
    return os.environ.get("TEMP_ROLES_ENABLED", "1").strip().lower() not in ("0", "false", "off", "no")


def active(db, guild_id, user_id, role_id) -> TempRole | None:
    return db.query(TempRole).filter_by(guild_id=guild_id, user_id=user_id, role_id=role_id, status="active").first()


def remember(db, guild_id, user_id, role_id, seconds, reason="", name="") -> None:
    """Take the role back after `seconds`. A second call moves the end. Commits."""
    row = active(db, guild_id, user_id, role_id)
    if row is None:
        row = TempRole(guild_id=guild_id, user_id=user_id, role_id=role_id, status="active")
        db.add(row)
    row.name, row.reason = (name or "")[:120] or None, (reason or "")[:300] or None
    row.ends_at, row.attempts = datetime.utcnow() + timedelta(seconds=seconds), 0
    db.commit()


def run_due(now: datetime | None = None) -> int:
    """Every minute: take back the roles whose time is up. Returns how many were taken."""
    now = now or datetime.utcnow()
    db, done = SessionLocal(), 0
    try:
        rows = (db.query(TempRole.id).join(Guild, Guild.id == TempRole.guild_id)
                .filter(TempRole.status == "active", TempRole.ends_at <= now)
                .order_by(TempRole.ends_at).limit(100).all())
        for (rid,) in rows:
            try:
                done += _take_back(db, db.get(TempRole, rid), now)
            except Exception:  # noqa: BLE001
                db.rollback()
                log.exception("temporary role %s failed", rid)
        return done
    finally:
        db.close()
        SessionLocal.remove()


def _take_back(db, row, now) -> bool:
    guild = db.get(Guild, row.guild_id)
    if not guild.is_served:
        row.ends_at = now + timedelta(hours=1)      # no bot there now: look again later, it isn't a failed try
        db.commit()
        return False
    try:
        discord_api.set_member_role(row.guild_id, row.user_id, row.role_id, False, bot_token_for(db, guild),
                                    "Temporary role ended")
    except requests.RequestException as exc:
        code = getattr(getattr(exc, "response", None), "status_code", 0)
        if code != 404:                             # 404: the person or the role is gone
            row.attempts = (row.attempts or 0) + 1
            if row.attempts < rp.max_attempts():
                row.ends_at = now + timedelta(seconds=rp.wait_seconds(row.attempts))
                db.commit()
                return False
            row.status = "failed"
            log.warning("temporary role %s not taken back: HTTP %s", row.id, code)
            if guild.owner_id:
                import access
                access.notify(db, guild.owner_id, "A temporary role wasn't removed",
                              f"In {guild.name}, {row.name or 'a member'} still has a role that should have ended. "
                              "Put the bot's role above it, then remove it by hand.", "warning")
            db.commit()
            return False
    row.status = "ended"
    db.commit()
    return True


def _start(guild_id, member, role_id, has_role, seconds, reason) -> str | None:
    """Save first, so a restart right after giving the role can't leave it on forever.
    Returns a refusal, or None."""
    db = SessionLocal()
    try:
        if has_role and active(db, guild_id, member.id, role_id) is None:
            return "They already have that role permanently. Remove it first if it should end."
        remember(db, guild_id, member.id, role_id, seconds, reason, str(member))
        return None
    finally:
        db.close()
        SessionLocal.remove()


def _forget(guild_id, user_id, role_id) -> None:
    db = SessionLocal()
    try:
        row = active(db, guild_id, user_id, role_id)
        if row:
            db.delete(row)
            db.commit()
    finally:
        db.close()
        SessionLocal.remove()


def refusal(interaction, role) -> str | None:
    """Why this role can't be given by this person, or None."""
    guild, me, who = interaction.guild, interaction.guild.me, interaction.user
    if role.id == guild.id or role.managed:
        return "That role can't be given by hand."
    if not me.guild_permissions.manage_roles:
        return "I need the Manage Roles permission."
    if role >= me.top_role:
        return "That role is above mine. Move my role higher first."
    if who.id != guild.owner_id and role >= who.top_role:
        return "You can only give roles below your own."
    return None


def attach_command(client) -> None:
    from gateway_components import attach_temp_roles
    attach_temp_roles(client)
