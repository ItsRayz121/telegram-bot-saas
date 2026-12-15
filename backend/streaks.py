"""Activity streaks: how many days in a row a member wrote in the group, with XP at milestones.
Official and custom bots; off by default. Days follow the group's time zone.

The message path calls touch() for every message, so it is cheap: a member already counted
today is answered from memory, and the database is written at most once per member per day.
The Discord board has its own copy of the rules (discord-board/backend/streaks.py).

Weekly highlights (highlights()) add streaks, quiz winners and rewards bought to the digest.
Kill switch: STREAKS_ENABLED=0 (nothing is counted or paid; nothing is deleted).
"""
import logging
import os
import threading
from datetime import date, datetime, timedelta

log = logging.getLogger(__name__)

KEY = "streaks"
DEFAULT_MILESTONES = {3: 10, 7: 30, 14: 60, 30: 150, 60: 300, 100: 500}
MAX_MILESTONES = 8
_seen: dict = {}                 # (chat_id, bot_key, user_id) -> the local day already counted
_seen_lock = threading.Lock()
_SEEN_MAX = 200_000


def enabled():
    return os.environ.get("STREAKS_ENABLED", "1").strip().lower() not in ("0", "false", "off", "no")


def _int(v, lo, hi):
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n if lo <= n <= hi else None


def config(section):
    raw = section if isinstance(section, dict) else {}
    ms = raw.get("milestones")
    milestones = {}
    if isinstance(ms, list):
        for m in ms[:MAX_MILESTONES]:
            d, x = _int((m or {}).get("days"), 2, 365), _int((m or {}).get("xp"), 0, 1000)
            if d is not None and x is not None:
                milestones[d] = x
    else:
        milestones = dict(DEFAULT_MILESTONES)
    return {"enabled": bool(raw.get("enabled")), "announce": raw.get("announce", True) is not False,
            "milestones": [{"days": d, "xp": milestones[d]} for d in sorted(milestones)]}


class StreakError(Exception):
    def __init__(self, message, status=400, code="invalid"):
        super().__init__(message)
        self.message, self.status, self.code = message, status, code


def save_settings(ref, body):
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
    cfg = config({"enabled": body.get("enabled"), "announce": body.get("announce", True), "milestones": ms})
    ref.save_section(KEY, cfg)
    return cfg


def local_day(tz, now=None) -> date:
    from zoneinfo import ZoneInfo
    now = now or datetime.utcnow()
    try:
        return now.replace(tzinfo=ZoneInfo("UTC")).astimezone(ZoneInfo(tz or "UTC")).date()
    except Exception:  # noqa: BLE001 - an unknown time zone name
        return now.date()


def _milestone_xp(cfg, days):
    return next((m["xp"] for m in cfg["milestones"] if m["days"] == days), None)


def touch(chat_id, bot_key, user_id, name, settings, tz, now=None):
    """Count today for this member. Returns the text to post when they reach a milestone, else None.
    Needs an app context. Never raises."""
    try:
        cfg = config((settings or {}).get(KEY))
        if not cfg["enabled"] or not enabled():
            return None
        today = local_day(tz, now)
        key = (str(chat_id), bot_key, int(user_id))
        with _seen_lock:
            if _seen.get(key) == today:
                return None
            if len(_seen) >= _SEEN_MAX:
                _seen.clear()
            _seen[key] = today
        return _count(str(chat_id), bot_key, int(user_id), name, cfg, today)
    except Exception as exc:  # noqa: BLE001 - a streak must never break the message path
        log.warning("streak not counted in %s: %s", chat_id, exc)
        try:
            from .models import db
            db.session.rollback()
        except Exception:  # noqa: BLE001
            pass
        return None


def _count(chat_id, bot_key, user_id, name, cfg, today):
    from sqlalchemy.exc import IntegrityError
    from .models import db, ActivityStreak
    q = ActivityStreak.query.filter_by(chat_id=chat_id, bot_key=bot_key, user_id=user_id)
    row = q.first()
    if row is None:
        db.session.add(ActivityStreak(chat_id=chat_id, bot_key=bot_key, user_id=user_id, name=(name or "")[:120],
                                      current=1, best=1, last_day=today))
        try:
            db.session.commit()
        except IntegrityError:              # another process counted the first day at the same moment
            db.session.rollback()
        return None
    if row.last_day == today:
        return None
    current = row.current + 1 if row.last_day == today - timedelta(days=1) else 1
    # Conditional: only the first message of the day moves the streak, even across processes.
    moved = (ActivityStreak.query.filter(ActivityStreak.id == row.id,
                                         (ActivityStreak.last_day.is_(None)) | (ActivityStreak.last_day != today))
             .update({"current": current, "best": max(row.best or 0, current), "last_day": today,
                      "name": (name or row.name or "")[:120], "updated_at": datetime.utcnow()},
                     synchronize_session=False))
    db.session.commit()
    if not moved:
        return None
    xp = _milestone_xp(cfg, current)
    if xp is None:
        return None
    if xp > 0:
        from . import group_ref, member_xp
        ref = group_ref.get(chat_id, bot_key)
        if ref is not None:
            member_xp.grant(ref, user_id, name, xp, f"streak {current}d")
    if not cfg["announce"]:
        return None
    return f"🔥 {name or 'A member'} wrote here {current} days in a row!" + (f" +{xp} XP" if xp else "")


# ── Dashboard ────────────────────────────────────────────────────────────────

def _alive(q, today):
    from .models import ActivityStreak
    return q.filter(ActivityStreak.last_day >= today - timedelta(days=1))


def overview(ref):
    from .models import ActivityStreak
    today = local_day(ref.timezone)
    q = ActivityStreak.query.filter_by(chat_id=ref.chat_id, bot_key=ref.bot_key)
    live = _alive(q, today)
    top = live.order_by(ActivityStreak.current.desc(), ActivityStreak.best.desc()).limit(10).all()
    best = q.order_by(ActivityStreak.best.desc()).limit(5).all()
    return {"settings": config(ref.section(KEY)), "kill_switch": not enabled(), "timezone": ref.timezone,
            "active": live.filter(ActivityStreak.current >= 2).count(),
            "top": [{"id": str(r.user_id), "name": r.name or "Member", "days": r.current} for r in top if r.current >= 2],
            "best": [{"id": str(r.user_id), "name": r.name or "Member", "days": r.best} for r in best if r.best >= 2]}


# ── Weekly highlights (for the digest) ───────────────────────────────────────

def _plain(text):
    """Names go into a Markdown message: drop the characters that would break it."""
    return "".join(ch for ch in str(text or "") if ch not in "*_`[]")[:60] or "Member"


def highlights(chat_id, bot_key, tz, days=7):
    """Lines for the digest: streaks, quiz winners and rewards bought in the period. Needs an app context."""
    from sqlalchemy import func
    from .models import db, ActivityStreak, QuizAnswer, RewardRedemption
    since = datetime.utcnow() - timedelta(days=days)
    lines = []
    try:
        today = local_day(tz)
        top = (_alive(ActivityStreak.query.filter_by(chat_id=chat_id, bot_key=bot_key), today)
               .filter(ActivityStreak.current >= 2).order_by(ActivityStreak.current.desc()).limit(3).all())
        if top:
            lines.append("🔥 Streaks: " + ", ".join(f"{_plain(r.name)} {r.current}d" for r in top))
        quiz = (db.session.query(func.max(QuizAnswer.name), func.count())
                .filter(QuizAnswer.chat_id == chat_id, QuizAnswer.bot_key == bot_key,
                        QuizAnswer.is_correct.is_(True), QuizAnswer.created_at >= since)
                .group_by(QuizAnswer.user_id).order_by(func.count().desc()).limit(3).all())
        if quiz:
            lines.append("🧠 Quiz: " + ", ".join(f"{_plain(n)} {c} right" for n, c in quiz))
        bought = (RewardRedemption.query.filter(RewardRedemption.chat_id == chat_id, RewardRedemption.bot_key == bot_key,
                                                RewardRedemption.status != "declined",
                                                RewardRedemption.created_at >= since).count())
        if bought:
            lines.append(f"🛍 Rewards bought: {bought}")
    except Exception as exc:  # noqa: BLE001 - highlights must never stop the digest
        log.warning("highlights skipped for %s: %s", chat_id, exc)
        db.session.rollback()
        return []
    return lines
