"""Birthdays: members save a day and month with /birthday, and the bot congratulates them
and can give them a role for the day. Official and custom bots; off by default. No birth
year is ever asked for. Same rules as the Telegram board's backend/birthdays.py (a copy).

Config: GuildSettings.extra["birthdays"]. Kill switch: BIRTHDAYS_ENABLED=0. Roles already
given are still taken back by the scheduled-action loop.
"""
from __future__ import annotations

import asyncio
import calendar
import logging
import os
from datetime import date, datetime, timedelta

import discord
import requests
from discord import app_commands
from sqlalchemy import and_, or_

import discord_api
import role_policy
import settings as settings_mod
from database import SessionLocal
from models import Birthday, Guild, GuildSettings
from social_alerts import AlertError, _channel
import temp_roles
from team_direct import bot_token_for

log = logging.getLogger(__name__)

KEY = "birthdays"
MESSAGE_MAX = 500
DEFAULT_MESSAGE = "🎂 Happy birthday {names}! Have a great day."
MAX_TRIES = 4                   # per birthday, one every 10 minutes
ROLE_HOURS = 24
HELP = "Use /birthday with a day and a month."


def enabled() -> bool:
    return os.environ.get("BIRTHDAYS_ENABLED", "1").strip().lower() not in ("0", "false", "off", "no")


def config(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    try:
        hour = min(23, max(0, int(raw.get("hour", 9))))
    except (TypeError, ValueError):
        hour = 9
    tz = str(raw.get("timezone") or "UTC")[:64]
    return {"enabled": bool(raw.get("enabled")), "channel_id": str(raw.get("channel_id") or ""), "hour": hour,
            "timezone": tz if _zone(tz) else "UTC", "role_id": str(raw.get("role_id") or ""),
            "message": str(raw.get("message") or "").strip()[:MESSAGE_MAX]}


def _zone(name):
    from zoneinfo import ZoneInfo
    try:
        return ZoneInfo(name)
    except Exception:  # noqa: BLE001 - not a timezone
        return None


def load(db, guild_id) -> dict:
    row = db.get(GuildSettings, guild_id)
    return config(((row.extra if row else None) or {}).get(KEY))


def valid(day, month) -> bool:
    return 1 <= month <= 12 and 1 <= day <= calendar.monthrange(2024, month)[1]


def spoken(day, month) -> str:
    return f"{day} {calendar.month_name[month]}"


def is_today(day, month, today) -> bool:
    """29 February is celebrated on the 28th in other years."""
    if (day, month) == (29, 2) and not calendar.isleap(today.year):
        day = 28
    return (day, month) == (today.day, today.month)


def days_until(day, month, today) -> int:
    for year in (today.year, today.year + 1):
        d = 28 if (day, month) == (29, 2) and not calendar.isleap(year) else day
        left = (date(year, month, d) - today).days
        if left >= 0:
            return left
    return 366


def local_now(tz, now) -> datetime:
    return now.replace(tzinfo=_zone("UTC")).astimezone(_zone(tz)).replace(tzinfo=None)


def save(guild_id: int, user_id: int, name: str, day: int | None, month: int | None, remove=False) -> str:
    """Handle /birthday. Returns the answer. Opens its own session."""
    db = SessionLocal()
    try:
        cfg = load(db, guild_id)
        if not enabled() or not cfg["enabled"]:
            return "This server doesn't celebrate birthdays right now."
        row = db.query(Birthday).filter_by(guild_id=guild_id, user_id=user_id).first()
        if remove:
            if row:
                db.delete(row)
                db.commit()
            return "Your birthday was removed." if row else "You haven't saved a birthday here."
        if not day or not month:
            return f"Your birthday here is {spoken(row.day, row.month)}." if row else HELP
        if not valid(day, month):
            return "That date doesn't exist."
        if row is None:
            row = Birthday(guild_id=guild_id, user_id=user_id)
            db.add(row)
        row.day, row.month = day, month     # greeted_year stays, so changing the date can't earn a second greeting
        row.name = (name or "")[:120]
        today, note = local_now(cfg["timezone"], datetime.utcnow()).date(), ""
        if is_today(day, month, today):     # or removing and saving it again would earn a greeting every time
            row.greeted_year, note = today.year, " Dates saved on the day itself are greeted from next year."
        db.commit()
        return f"Saved: {spoken(day, month)}.{note}"
    finally:
        db.close()
        SessionLocal.remove()


def attach_command(client) -> None:
    months = [app_commands.Choice(name=calendar.month_name[m], value=m) for m in range(1, 13)]

    @client.tree.command(name="birthday", description="Save, show or remove your birthday in this server.")
    @app_commands.describe(day="Day of the month", month="Month", remove="Remove your saved birthday")
    @app_commands.choices(month=months)
    async def birthday(interaction: discord.Interaction, day: app_commands.Range[int, 1, 31] | None = None,
                       month: app_commands.Choice[int] | None = None, remove: bool = False) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this in a server.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        answer = await asyncio.to_thread(save, interaction.guild.id, interaction.user.id, interaction.user.name,
                                         day, month.value if month else None, remove)
        await interaction.followup.send(answer, ephemeral=True)


# ── Dashboard ────────────────────────────────────────────────────────────────

def overview(db, guild) -> dict:
    cfg = load(db, guild.id)
    today = local_now(cfg["timezone"], datetime.utcnow()).date()
    rows = sorted(db.query(Birthday).filter_by(guild_id=guild.id).all(), key=lambda b: days_until(b.day, b.month, today))
    return {"settings": cfg, "total": len(rows), "kill_switch": not enabled(), "timezone": cfg["timezone"],
            "default_message": DEFAULT_MESSAGE,
            "upcoming": [{"id": b.id, "name": b.name or "Member", "date": spoken(b.day, b.month),
                          "days": days_until(b.day, b.month, today)} for b in rows[:10]]}


def save_settings(db, guild, body) -> dict:
    cfg, old = config(body), load(db, guild.id)
    if cfg["enabled"] and not cfg["channel_id"]:
        raise AlertError("Choose a channel.")
    if cfg["channel_id"] and cfg["channel_id"] != old["channel_id"]:
        cfg["channel_id"] = str(_channel(db, guild, cfg["channel_id"]))
    if cfg["role_id"] and cfg["role_id"] != old["role_id"]:
        _check_role(db, guild, cfg["role_id"])
    return settings_mod.save_extra(db, guild.id, KEY, cfg)


def _check_role(db, guild, role_id):
    """Anyone who types a date gets this role, so it must never carry power."""
    try:
        roles = discord_api.get_guild_roles(guild.id, bot_token_for(db, guild))
    except requests.RequestException:
        raise AlertError("Discord didn't answer. Try again in a minute.", 502, "discord")
    role = next((r for r in roles if str(r.get("id")) == role_id), None)
    if role is None or role.get("managed") or role_id == str(guild.id):
        raise AlertError("The bot can't give that role.")
    if role_policy.dangerous_perms(role.get("permissions")):
        raise AlertError("That role has staff permissions. Anyone can set a birthday, so pick a role without them.")


# ── Greeting ─────────────────────────────────────────────────────────────────

def _member(guild_id, user_id, token) -> dict | None:
    """The member, None when they left, {} when Discord didn't say."""
    try:
        return discord_api.get_member(guild_id, user_id, token)
    except requests.RequestException:
        return {}


def _give_role(db, guild, cfg, b, member, token):
    role_id = int(cfg["role_id"])
    if "roles" not in member or str(role_id) in [str(r) for r in member["roles"]]:
        return          # unknown, or they have it for good: taking it back later would be wrong
    if not temp_roles.enabled() or role_policy.check_roles(db, guild.id, [role_id]):
        return          # the role became a staff role after it was chosen
    temp_roles.remember(db, guild.id, b.user_id, role_id, ROLE_HOURS * 3600, "Birthday", b.name)
    try:
        discord_api.set_member_role(guild.id, b.user_id, role_id, True, token, "Birthday")
    except requests.RequestException as exc:
        log.info("birthday role not given in %s: %s", guild.id, exc.__class__.__name__)
        db.delete(temp_roles.active(db, guild.id, b.user_id, role_id))
        db.commit()


def _greet(db, guild, cfg, rows, year) -> int:
    """One message for everyone whose birthday it is in this server. Returns how many were greeted."""
    token = bot_token_for(db, guild)
    members = {b.user_id: _member(guild.id, b.user_id, token) for b in rows}
    here = [b for b in rows if members[b.user_id] is not None]
    for b in rows:
        b.tries = (b.tries or 0) + 1 if b in here else 0
        b.greeted_year = year           # saved first: a crash here loses a greeting, never doubles it
    db.commit()
    if not here:
        return 0
    names, text = ", ".join(f"<@{b.user_id}>" for b in here), cfg["message"] or DEFAULT_MESSAGE
    problem = permanent = None
    try:
        discord_api.post_message(int(cfg["channel_id"]), token, text.replace("{names}", names) if "{names}" in text else f"{names} {text}",
                                 ping_users=[b.user_id for b in here])
    except requests.RequestException as exc:
        from giveaways import _problem
        problem, permanent = _problem(exc)
    give_up = problem and (permanent or max(b.tries for b in here) >= MAX_TRIES)
    for b in here:
        if not problem or give_up:
            b.tries = 0
        else:
            b.greeted_year = None
    if give_up and guild.owner_id:
        import access
        access.notify(db, guild.owner_id, "A birthday message wasn't posted", f"In {guild.name}: {problem}", "warning")
    db.commit()
    if problem:
        return 0
    if cfg["role_id"]:
        for b in here:
            _give_role(db, guild, cfg, b, members[b.user_id], token)
    return len(here)


def run_due(now: datetime | None = None) -> int:
    """Every 10 minutes: greet the people whose birthday it is in the server's timezone."""
    if not enabled():
        return 0
    now = now or datetime.utcnow()
    days = {(d.day, d.month) for d in (now - timedelta(days=1), now, now + timedelta(days=1))}
    if (28, 2) in days:
        days.add((29, 2))
    db, greeted = SessionLocal(), 0
    try:
        servers: dict[int, list[int]] = {}
        for bid, gid in (db.query(Birthday.id, Birthday.guild_id)
                         .filter(or_(*(and_(Birthday.day == d, Birthday.month == m) for d, m in days))).limit(2000)):
            servers.setdefault(gid, []).append(bid)
        for gid, ids in servers.items():
            try:
                guild, cfg = db.get(Guild, gid), load(db, gid)
                if guild is None or not guild.is_served or not cfg["enabled"] or not cfg["channel_id"]:
                    continue
                local = local_now(cfg["timezone"], now)
                due = [b for b in db.query(Birthday).filter(Birthday.id.in_(ids)).all()
                       if is_today(b.day, b.month, local.date()) and local.hour >= cfg["hour"] and b.greeted_year != local.year]
                if due:
                    greeted += _greet(db, guild, cfg, due[:30], local.year)
            except Exception:  # noqa: BLE001
                db.rollback()
                log.exception("birthdays failed in %s", gid)
        return greeted
    finally:
        db.close()
        SessionLocal.remove()
