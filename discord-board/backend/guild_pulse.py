"""Live bits for a server's dashboard header, kept deliberately small:

- bot_online: is the bot serving this server alive right now (heartbeat < ONLINE_WITHIN)?
  None when no heartbeat was ever recorded (shown as nothing, never as "offline").
- member_count / online_count: Discord's approximate counts, cached per server for
  COUNTS_TTL so a dashboard polling every minute costs at most one Discord call.
  A failed call falls back to the stored member count.
- recent: the latest moderation actions (ProtectionEvent, action != "none").

Bot side: heartbeat() is called once a minute from the bot's 60 s loop.
Kill switch: GUILDIZER_LIVE_PULSE_ENABLED=0 (endpoint answers 404, the UI hides it).
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta

import discord_api
from models import BotHeartbeat, CustomBot, Guild, ProtectionEvent

log = logging.getLogger("guildizer.pulse")

ONLINE_WITHIN = timedelta(minutes=3)
COUNTS_TTL = 120.0
RECENT_LIMIT = 3
_counts: dict[int, tuple[float, int | None, int | None]] = {}


def heartbeat(db, custom_bot_id: int | None) -> None:
    """Stamp this bot identity as alive. Caller commits."""
    identity = int(custom_bot_id or 0)
    row = db.get(BotHeartbeat, identity)
    if row is None:
        db.add(BotHeartbeat(identity=identity, beat_at=datetime.utcnow()))
    else:
        row.beat_at = datetime.utcnow()


def bot_online(db, guild: Guild) -> bool | None:
    row = db.get(BotHeartbeat, int(guild.custom_bot_id or 0))
    if row is None or row.beat_at is None:
        return None
    return datetime.utcnow() - row.beat_at < ONLINE_WITHIN


def _bot_token(db, guild: Guild) -> str | None:
    if guild.custom_bot_id is None:
        return None
    import crypto
    cb = db.get(CustomBot, guild.custom_bot_id)
    return crypto.decrypt_token(cb.token_encrypted) if cb is not None else None


def counts(db, guild: Guild) -> tuple[int, int | None]:
    """(member_count, online_count). Never raises."""
    now = time.time()
    hit = _counts.get(guild.id)
    if hit is None or hit[0] <= now:
        members = online = None
        try:
            info = discord_api.get_guild_counts(guild.id, _bot_token(db, guild))
            members = info.get("approximate_member_count")
            online = info.get("approximate_presence_count")
        except Exception:  # noqa: BLE001 - Discord slow/down: show the stored count
            log.debug("member counts failed for %s", guild.id, exc_info=True)
        hit = (now + COUNTS_TTL, members, online)
        _counts[guild.id] = hit
        if members and int(members) != (guild.member_count or 0):
            try:
                guild.member_count = int(members)
                db.commit()
            except Exception:  # noqa: BLE001
                db.rollback()
    members = hit[1] if hit[1] else (guild.member_count or 0)
    return int(members), (int(hit[2]) if hit[2] is not None else None)


def recent_actions(db, guild_id: int) -> list[dict]:
    rows = (
        db.query(ProtectionEvent)
        .filter(ProtectionEvent.guild_id == guild_id, ProtectionEvent.action != "none")
        .order_by(ProtectionEvent.created_at.desc(), ProtectionEvent.id.desc())
        .limit(RECENT_LIMIT)
        .all()
    )
    return [r.to_dict() for r in rows]


def pulse(db, guild: Guild) -> dict:
    if guild.is_served:
        members, online = counts(db, guild)
    else:   # the bot isn't there: Discord would refuse, so don't ask
        members, online = guild.member_count or 0, None
    return {
        "bot_online": bot_online(db, guild) if guild.is_served else None,
        "member_count": members,
        "online_count": online,
        "recent": recent_actions(db, guild.id),
    }
