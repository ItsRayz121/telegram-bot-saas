"""Night mode for Discord servers: chosen channels go read-only for @everyone in a daily window,
then open again exactly as they were. Works for the official bot and custom bots (REST, with
the token of the bot that serves the server). Off by default. Same idea as the Telegram
board's night mode, adapted: Discord locks channels, not a whole chat.

Closing a channel saves the @everyone permission overwrite it had (or that it had none) and
then denies Send messages, Send in threads and Create threads. Opening puts the saved overwrite
back, or removes ours when there was none. Roles that are allowed to send in a channel (for
example staff) can still write. A notice can be posted at close and at open.

State lives in NightLock rows, never in settings. Retry cap: a close is tried 3 times, then
the owner is told once and the night is skipped; opening keeps trying every 5 minutes until
it works, so a server is never left locked.
Kill switch: NIGHT_MODE=off (never closes; still opens every channel it closed).
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta

import requests

import discord_api
import settings as settings_mod
from database import SessionLocal
from models import Guild, GuildSettings, NightLock
from social_alerts import AlertError as NightError, _channel
from team_direct import bot_token_for

log = logging.getLogger(__name__)

KEY = "night_mode"
MAX_CHANNELS = 10
SEND = 1 << 11
SEND_IN_THREADS = 1 << 38
CREATE_PUBLIC_THREADS = 1 << 35
CREATE_PRIVATE_THREADS = 1 << 36
LOCK = SEND | SEND_IN_THREADS | CREATE_PUBLIC_THREADS | CREATE_PRIVATE_THREADS
CLOSE_TRIES = 3
REOPEN_EVERY = timedelta(minutes=5)
REOPEN_TRIES = 5          # then it stops and waits for the owner: a Save in Night mode tries again
DEFAULT_CLOSE = "🌙 This channel is closed for the night and opens again at {open_time}."
DEFAULT_OPEN = "☀️ Good morning! The channel is open again."
TEXT_MAX = 500


def kill_switch_on() -> bool:
    return os.environ.get("NIGHT_MODE", "on").strip().lower() in ("0", "off", "false", "no")


def _hhmm(v, default):
    s = str(v or default)
    try:
        h, m = s.split(":")
        h, m = int(h), int(m)
    except (ValueError, TypeError):
        return default
    return f"{h:02d}:{m:02d}" if 0 <= h <= 23 and 0 <= m <= 59 else default


def _zone(name):
    from zoneinfo import ZoneInfo
    try:
        return ZoneInfo(name)
    except Exception:  # noqa: BLE001
        return None


def config(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    days = [d for d in (raw.get("days") if isinstance(raw.get("days"), list) else range(7)) if isinstance(d, int) and 0 <= d <= 6]
    tz = str(raw.get("timezone") or "UTC")[:64]
    chans = [str(c) for c in (raw.get("channel_ids") or []) if str(c).isdigit()][:MAX_CHANNELS]
    return {"enabled": bool(raw.get("enabled")), "start": _hhmm(raw.get("start"), "00:00"),
            "end": _hhmm(raw.get("end"), "06:00"), "days": sorted(set(days)),
            "timezone": tz if _zone(tz) else "UTC", "channel_ids": chans,
            "close_message": str(raw.get("close_message") or "").strip()[:TEXT_MAX],
            "open_message": str(raw.get("open_message") or "").strip()[:TEXT_MAX],
            "notify": raw.get("notify", True) is not False}


def load(db, guild_id) -> dict:
    row = db.get(GuildSettings, guild_id)
    return config(((row.extra if row else None) or {}).get(KEY))


def save_settings(db, guild, body) -> dict:
    ids = body.get("channel_ids") or []
    if not isinstance(ids, list) or len(ids) > MAX_CHANNELS:
        raise NightError(f"Choose up to {MAX_CHANNELS} channels.")
    if body.get("timezone") and not _zone(str(body["timezone"])):
        raise NightError("Choose a time zone.")
    cfg = config(body)
    if cfg["start"] == cfg["end"]:
        raise NightError("The closing and opening times must differ.")
    if cfg["enabled"] and not cfg["channel_ids"]:
        raise NightError("Choose at least one channel.")
    if not cfg["days"] and cfg["enabled"]:
        raise NightError("Choose at least one day.")
    old = set(load(db, guild.id)["channel_ids"])
    for cid in cfg["channel_ids"]:
        if cid not in old:
            _channel(db, guild, cid)          # a text channel of this very server
    lock = db.get(NightLock, guild.id)
    if cfg["enabled"] and lock is None:
        db.add(NightLock(guild_id=guild.id, saved={}, closed_channels=[], state="open", attempts=0))
    elif lock is not None and lock.state == "stuck":             # the owner fixed it: try opening again
        lock.state, lock.attempts, lock.next_try_at = "closed", 0, None
    return settings_mod.save_extra(db, guild.id, KEY, cfg)


def _minutes(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def should_be_closed(cfg, now_utc) -> bool:
    """Inside the window on a chosen day. A window past midnight belongs to the day it starts."""
    local = now_utc.replace(tzinfo=_zone("UTC")).astimezone(_zone(cfg["timezone"])).replace(tzinfo=None)
    start, end, now = _minutes(cfg["start"]), _minutes(cfg["end"]), local.hour * 60 + local.minute
    if start < end:
        return start <= now < end and local.weekday() in cfg["days"]
    if now >= start:
        return local.weekday() in cfg["days"]
    if now < end:
        return (local - timedelta(days=1)).weekday() in cfg["days"]
    return False


def render(text, cfg) -> str:
    return text.replace("{open_time}", cfg["end"]).replace("{close_time}", cfg["start"])


def _overwrite(channel, role_id):
    for o in channel.get("permission_overwrites") or []:
        if str(o.get("id")) == str(role_id) and int(o.get("type", 0)) == 0:
            return {"allow": str(o.get("allow", "0")), "deny": str(o.get("deny", "0"))}
    return None


def close(db, guild, cfg, lock) -> str | None:
    """Lock the channels. Returns a problem or None. The caller commits.

    Each channel's "before" is committed *before* the lock is applied, so a crash in
    between can never leave a lock we don't know how to undo. A saved entry for a
    channel that was never locked is harmless: reopening just puts back what was there."""
    token = bot_token_for(db, guild)
    channels = {str(c["id"]): c for c in discord_api.get_guild_channels(guild.id, token)}
    problem = None
    for cid in cfg["channel_ids"]:
        ch = channels.get(cid)
        if ch is None or cid in (lock.saved or {}):        # gone, or already locked by us: keep its true "before"
            continue
        before = _overwrite(ch, guild.id)
        allow = int(before["allow"]) if before else 0
        deny = int(before["deny"]) if before else 0
        lock.saved = {**(lock.saved or {}), cid: before}
        db.commit()
        if cfg["notify"] and not lock.attempts:   # before the lock (it stops the bot posting too); once a night
            try:
                discord_api.post_message(int(cid), token, render(cfg["close_message"] or DEFAULT_CLOSE, cfg))
            except requests.RequestException:
                pass
        try:
            discord_api.set_channel_overwrite(int(cid), guild.id, allow & ~LOCK, deny | LOCK, token, "Night mode")
        except requests.RequestException as exc:
            lock.saved = {k: v for k, v in (lock.saved or {}).items() if k != cid}
            db.commit()
            problem = f"#{ch.get('name', cid)}: {_why(exc)}"
            break
    return problem


def reopen(db, guild, cfg, lock) -> str | None:
    """Put every saved overwrite back. Returns a problem or None. The caller commits."""
    token = bot_token_for(db, guild)
    left = dict(lock.saved or {})
    for cid, before in list(left.items()):
        try:
            if before is None:
                discord_api.delete_channel_overwrite(int(cid), guild.id, token, "Night mode over")
            else:
                discord_api.set_channel_overwrite(int(cid), guild.id, int(before["allow"]), int(before["deny"]), token,
                                                  "Night mode over")
            left.pop(cid)
        except requests.RequestException as exc:
            if getattr(getattr(exc, "response", None), "status_code", None) == 404:      # channel deleted
                left.pop(cid)
                continue
            lock.saved = left
            return _why(exc)
    lock.saved = {}
    if cfg["notify"]:
        for cid in (lock.closed_channels or []):
            if cid in cfg["channel_ids"]:
                try:
                    discord_api.post_message(int(cid), token, render(cfg["open_message"] or DEFAULT_OPEN, cfg))
                except requests.RequestException:
                    pass
    return None


def _why(exc) -> str:
    code = getattr(getattr(exc, "response", None), "status_code", None)
    if code == 403:
        return "The bot needs the Manage Channels permission (Manage Permissions on the channel)."
    if code == 404:
        return "The channel no longer exists."
    return "Discord didn't answer."


def _tell(db, guild, title, body):
    import access
    if guild.owner_id:
        access.notify(db, guild.owner_id, title, body, "error")


def run_due(now=None) -> int:
    """One pass over the servers that use night mode (they have a NightLock row). Returns actions taken."""
    now = now or datetime.utcnow()
    db = SessionLocal()
    done = 0
    try:
        for lock in db.query(NightLock).all():
            try:
                done += _step(db, lock, now)
                db.commit()
            except Exception as exc:  # noqa: BLE001 - one server never stops the others
                db.rollback()
                log.warning("night mode in %s failed: %s", lock.guild_id, exc)
        return done
    finally:
        db.close()
        SessionLocal.remove()


def _step(db, lock, now) -> int:
    cfg = load(db, lock.guild_id)
    want = cfg["enabled"] and not kill_switch_on() and should_be_closed(cfg, now)
    if lock.state == "stuck" or (want and lock.state in ("closed", "skipped")):
        return 0
    if not want:
        if lock.state == "skipped":
            lock.state, lock.attempts, lock.next_try_at = "open", 0, None
        if not lock.saved:
            if lock.state != "open":
                lock.state, lock.attempts, lock.next_try_at = "open", 0, None
            if not cfg["enabled"]:
                db.delete(lock)                     # night mode off and nothing to undo
            return 0
    if lock.next_try_at and lock.next_try_at > now:
        return 0
    guild = db.get(Guild, lock.guild_id)
    if guild is None:
        return 0
    if want:
        problem = close(db, guild, cfg, lock)
        lock.closed_channels = sorted(set(lock.closed_channels or []) | set(cfg["channel_ids"]))
        if not problem:
            lock.state, lock.attempts, lock.next_try_at, lock.closed_at = "closed", 0, None, now
            return 1
        lock.attempts += 1
        lock.next_try_at = now + timedelta(minutes=5)
        if lock.attempts >= CLOSE_TRIES:
            reopen(db, guild, cfg, lock)            # never leave half the channels locked
            lock.state, lock.attempts, lock.next_try_at = "skipped", 0, None
            _tell(db, guild, "Night mode couldn't close channels",
                  f"{guild.name}: {problem} Tonight is skipped; it tries again next time.")
        return 0
    problem = reopen(db, guild, cfg, lock)
    if problem:
        lock.attempts += 1
        lock.next_try_at = now + REOPEN_EVERY
        if lock.attempts >= REOPEN_TRIES:           # capped: never retry forever
            lock.state, lock.next_try_at = "stuck", None
            _tell(db, guild, "Night mode couldn't open channels",
                  f"{guild.name}: {problem} Fix that, then press Save in Night mode to open them.")
        return 0
    lock.state, lock.attempts, lock.next_try_at, lock.closed_channels = "open", 0, None, []
    return 1


def overview(db, guild) -> dict:
    lock = db.get(NightLock, guild.id)
    return {"settings": load(db, guild.id), "kill_switch": kill_switch_on(),
            "closed": bool(lock and lock.saved), "state": lock.state if lock else "open",
            "default_close": DEFAULT_CLOSE, "default_open": DEFAULT_OPEN}
