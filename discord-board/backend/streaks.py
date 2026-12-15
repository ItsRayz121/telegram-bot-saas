"""Activity streaks: how many days in a row a member wrote in the server, with XP at milestones.
Works for the official bot and custom bots. Off by default. Same rules as the Telegram board's
backend/streaks.py (a copy, not an import).

The message path calls touch() for every message, so it is cheap: a member already counted
today is answered from memory, and the database is written at most once per member per day.
Days follow the time zone saved with the streak settings.

Weekly highlights (highlights()) add streaks, quiz winners and rewards bought to the digest.
Config: GuildSettings.extra["streaks"]. Kill switch: STREAKS_ENABLED=0 (nothing is counted or
paid; nothing is deleted).
"""
from __future__ import annotations

import logging
import os
import threading
from datetime import date, datetime, timedelta

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

import settings as settings_mod
from database import SessionLocal
from models import ActivityStreak, GuildSettings, QuizAnswer, RewardRedemption
from social_alerts import AlertError as StreakError

log = logging.getLogger(__name__)

KEY = "streaks"
DEFAULT_MILESTONES = {3: 10, 7: 30, 14: 60, 30: 150, 60: 300, 100: 500}
MAX_MILESTONES = 8
_seen: dict = {}                 # (guild_id, user_id) -> the local day already counted
_seen_lock = threading.Lock()
_SEEN_MAX = 200_000


def enabled() -> bool:
    return os.environ.get("STREAKS_ENABLED", "1").strip().lower() not in ("0", "false", "off", "no")


def _int(v, lo, hi):
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n if lo <= n <= hi else None


def _zone(name):
    from zoneinfo import ZoneInfo
    try:
        return ZoneInfo(name)
    except Exception:  # noqa: BLE001 - not a time zone
        return None


def config(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    ms = raw.get("milestones")
    milestones = {}
    if isinstance(ms, list):
        for m in ms[:MAX_MILESTONES]:
            d, x = _int((m or {}).get("days"), 2, 365), _int((m or {}).get("xp"), 0, 1000)
            if d is not None and x is not None:
                milestones[d] = x
    else:
        milestones = dict(DEFAULT_MILESTONES)
    tz = str(raw.get("timezone") or "UTC")[:64]
    return {"enabled": bool(raw.get("enabled")), "announce": raw.get("announce", True) is not False,
            "timezone": tz if _zone(tz) else "UTC",
            "milestones": [{"days": d, "xp": milestones[d]} for d in sorted(milestones)]}


def load(db, guild_id) -> dict:
    row = db.get(GuildSettings, guild_id)
    return config(((row.extra if row else None) or {}).get(KEY))


def save_settings(db, guild, body) -> dict:
    ms = body.get("milestones") or []
    if not isinstance(ms, list) or len(ms) > MAX_MILESTONES:
        raise StreakError(f"Up to {MAX_MILESTONES} milestones.")
    days = []
    for m in ms:
        d, x = _int((m or {}).get("days"), 2, 365), _int((m or {}).get("xp"), 0, 1000)
        if d is None:
            raise StreakError("Milestone days must be between 2 and 365.")
        if x is None:
            raise StreakError("Milestone XP must be between 0 and 1000.")
        if d in days:
            raise StreakError("Two milestones have the same number of days.")
        days.append(d)
    if body.get("timezone") and not _zone(str(body["timezone"])):
        raise StreakError("Choose a time zone.")
    cfg = config({"enabled": body.get("enabled"), "announce": body.get("announce", True),
                  "timezone": body.get("timezone"), "milestones": ms})
    return settings_mod.save_extra(db, guild.id, KEY, cfg)


def local_day(tz, now=None) -> date:
    now = now or datetime.utcnow()
    zone = _zone(tz or "UTC")
    if zone is None:
        return now.date()
    return now.replace(tzinfo=_zone("UTC")).astimezone(zone).date()


def touch(guild_id: int, user_id: int, name: str, raw_cfg, now=None) -> str | None:
    """Count today for this member. Returns the text to post at a milestone, else None.
    Sync (run it in a thread); opens its own session. Never raises."""
    try:
        cfg = config(raw_cfg)
        if not cfg["enabled"] or not enabled():
            return None
        today = local_day(cfg["timezone"], now)
        key = (int(guild_id), int(user_id))
        with _seen_lock:
            if _seen.get(key) == today:
                return None
            if len(_seen) >= _SEEN_MAX:
                _seen.clear()
            _seen[key] = today
    except Exception as exc:  # noqa: BLE001
        log.warning("streak not counted in %s: %s", guild_id, exc)
        return None
    db = SessionLocal()
    try:
        return _count(db, int(guild_id), int(user_id), name, cfg, today)
    except Exception as exc:  # noqa: BLE001 - a streak must never break the message path
        db.rollback()
        log.warning("streak not counted in %s: %s", guild_id, exc)
        return None
    finally:
        db.close()
        SessionLocal.remove()


def _count(db, guild_id, user_id, name, cfg, today):
    row = db.query(ActivityStreak).filter_by(guild_id=guild_id, user_id=user_id).first()
    if row is None:
        db.add(ActivityStreak(guild_id=guild_id, user_id=user_id, name=(name or "")[:120], current=1, best=1,
                              last_day=today))
        try:
            db.commit()
        except IntegrityError:          # another process counted the first day at the same moment
            db.rollback()
        return None
    if row.last_day == today:
        return None
    current = row.current + 1 if row.last_day == today - timedelta(days=1) else 1
    # Conditional: only the first message of the day moves the streak, even across processes.
    moved = (db.query(ActivityStreak)
             .filter(ActivityStreak.id == row.id, (ActivityStreak.last_day.is_(None)) | (ActivityStreak.last_day != today))
             .update({"current": current, "best": max(row.best or 0, current), "last_day": today,
                      "name": (name or row.name or "")[:120], "updated_at": datetime.utcnow()},
                     synchronize_session=False))
    xp = next((m["xp"] for m in cfg["milestones"] if m["days"] == current), None) if moved else None
    if xp:
        import leveling
        leveling.add_xp(db, guild_id, user_id, xp, name, reason=f"streak {current}d")
    db.commit()
    if xp is None or not cfg["announce"]:
        return None
    return f"🔥 {name or 'A member'} wrote here {current} days in a row!" + (f" +{xp} XP" if xp else "")


# ── Dashboard ────────────────────────────────────────────────────────────────

def _alive(q, today):
    return q.filter(ActivityStreak.last_day >= today - timedelta(days=1))


def overview(db, guild) -> dict:
    cfg = load(db, guild.id)
    today = local_day(cfg["timezone"])
    q = db.query(ActivityStreak).filter_by(guild_id=guild.id)
    live = _alive(q, today)
    top = live.order_by(ActivityStreak.current.desc(), ActivityStreak.best.desc()).limit(10).all()
    best = q.order_by(ActivityStreak.best.desc()).limit(5).all()
    return {"settings": cfg, "kill_switch": not enabled(), "timezone": cfg["timezone"],
            "active": live.filter(ActivityStreak.current >= 2).count(),
            "top": [{"id": str(r.user_id), "name": r.name or "Member", "days": r.current} for r in top if r.current >= 2],
            "best": [{"id": str(r.user_id), "name": r.name or "Member", "days": r.best} for r in best if r.best >= 2]}


# ── Highlights (for the digest) ──────────────────────────────────────────────

def _plain(text) -> str:
    import discord
    return discord.utils.escape_markdown(str(text or "Member"))[:60]


def highlights(guild_id: int, days: int = 7) -> list[str]:
    """Lines for the digest: streaks, quiz winners and rewards bought in the period. Opens its own session."""
    since = datetime.utcnow() - timedelta(days=days)
    db = SessionLocal()
    lines = []
    try:
        today = local_day(load(db, guild_id)["timezone"])
        top = (_alive(db.query(ActivityStreak).filter_by(guild_id=guild_id), today)
               .filter(ActivityStreak.current >= 2).order_by(ActivityStreak.current.desc()).limit(3).all())
        if top:
            lines.append("🔥 Streaks: " + ", ".join(f"{_plain(r.name)} {r.current}d" for r in top))
        quiz = (db.query(func.max(QuizAnswer.name), func.count())
                .filter(QuizAnswer.guild_id == guild_id, QuizAnswer.is_correct.is_(True), QuizAnswer.created_at >= since)
                .group_by(QuizAnswer.user_id).order_by(func.count().desc()).limit(3).all())
        if quiz:
            lines.append("🧠 Quiz: " + ", ".join(f"{_plain(n)} {c} right" for n, c in quiz))
        bought = (db.query(RewardRedemption).filter(RewardRedemption.guild_id == guild_id,
                                                    RewardRedemption.status != "declined",
                                                    RewardRedemption.created_at >= since).count())
        if bought:
            lines.append(f"🛍 Rewards bought: {bought}")
        return lines
    except Exception as exc:  # noqa: BLE001 - highlights must never stop the digest
        log.warning("highlights skipped for %s: %s", guild_id, exc)
        return []
    finally:
        db.close()
        SessionLocal.remove()
