"""Tiny "is there any work?" queries for the bot's 20 s and 1 min loops.

The loops run once per bot identity and used to read every queue, full rows each time, just to
find them empty. This asks for yes/no flags in one query per group ("fast" for the 20 s loop,
"minute" for the 1 min ones), shared by every identity in the process, and a queue is only read
when its flag is on.

- A flag may be on with nothing to do (the queue is then read, as before), so every condition
  here must be the same as the queue's own or wider. It is only off when the queue was empty at
  most WORK_PULSE_SECONDS ago (default 10 s).
- If the query fails, every flag is on, so a problem here never hides work.
- Kill switch: WORK_PULSE_SECONDS=0 reads every queue on every pass again.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, timedelta

from sqlalchemy import and_, exists, or_, select

from database import SessionLocal
from models import (
    BotDm, Campaign, CampaignSubmission, GameRound, Giveaway, GuildBackup, GuildEvent, GuildSettings,
    NightLock, PendingVerification, Poll, QuizConfig, QuizRound, Reminder, ScheduledMessage,
    ScheduledModAction, ServerCounter, SocialAlert, TempRole,
)

log = logging.getLogger(__name__)


def _ttl() -> float:
    try:
        return max(0.0, float(os.getenv("WORK_PULSE_SECONDS", "10")))
    except ValueError:
        return 10.0


def _fast(now) -> dict:
    return {
        "post": exists().where(Campaign.needs_post.is_(True), Campaign.status == "active"),
        # Wider than campaigns_to_close() on purpose; that function makes the real decision.
        "close": exists().where(
            Campaign.post_status == "posted", Campaign.message_id.isnot(None),
            or_(and_(Campaign.status == "active", Campaign.ends_at <= now),
                and_(Campaign.status == "closed", Campaign.posted_at >= now - timedelta(days=14)))),
        "unpost": exists().where(Campaign.needs_unpost.is_(True)),
        "notices": exists().where(CampaignSubmission.notify_status == "pending"),
        "backups": exists().where(or_(GuildBackup.needs_snapshot.is_(True), GuildBackup.needs_restore.is_(True))),
    }


def _minute(now) -> dict:
    from counters import EVERY as counters_every
    return {
        "commands": exists().where(GuildSettings.commands_dirty.is_(True)),
        "reminders": exists().where(Reminder.delivered.is_(False), Reminder.due_at <= now),
        "mod_actions": exists().where(ScheduledModAction.done.is_(False), ScheduledModAction.due_at <= now),
        "verification": exists().where(PendingVerification.expires_at <= now),
        "messages": exists().where(ScheduledMessage.enabled.is_(True), ScheduledMessage.next_run_at <= now),
        "polls": exists().where(or_(
            and_(Poll.needs_post.is_(True), Poll.status.in_(("pending", "scheduled"))),
            and_(Poll.status == "open", Poll.ends_at <= now))),
        "events": exists().where(or_(
            GuildEvent.needs_create.is_(True), GuildEvent.needs_delete.is_(True),
            and_(GuildEvent.status == "created",
                 or_(GuildEvent.start_at <= now,
                     and_(GuildEvent.reminded.is_(False), GuildEvent.remind_minutes > 0))))),
        "campaign_roles": exists().where(
            CampaignSubmission.campaign_id == Campaign.id, CampaignSubmission.status == "verified",
            CampaignSubmission.role_granted_at.is_(None),
            Campaign.settings["reward_role_id"].as_string().isnot(None)),
        "dms": exists().where(BotDm.status.in_(("pending", "sending")), BotDm.next_try_at <= now),
        # An active giveaway or live quiz also has a count to refresh in its message.
        "giveaways": exists().where(or_(Giveaway.status == "active",
                                        and_(Giveaway.status == "ended", Giveaway.announce_at <= now))),
        "quizzes": or_(
            exists().where(or_(QuizRound.status == "live",
                               and_(QuizRound.status == "scheduled", QuizRound.post_at <= now))),
            exists().where(QuizConfig.auto.is_(True), QuizConfig.next_at <= now)),
        "temp_roles": exists().where(TempRole.status == "active", TempRole.ends_at <= now),
        "counters": exists().where(ServerCounter.problem.is_(None), ServerCounter.checked_at <= now - counters_every),
        "night_mode": exists().where(NightLock.guild_id.isnot(None)),
        "games": exists().where(GameRound.status == "live", GameRound.ends_at <= now),
        "social": exists().where(SocialAlert.active.is_(True), SocialAlert.next_check_at <= now),
    }


GROUPS = {"fast": _fast, "minute": _minute}
QUEUES = {g: tuple(f(datetime(2026, 1, 1))) for g, f in GROUPS.items()}

_lock = threading.Lock()
_last: dict[str, tuple[float, dict]] = {}


def _read(group: str = "fast") -> dict:
    flags = GROUPS[group](datetime.utcnow())
    db = SessionLocal()
    try:
        row = db.execute(select(*[c.label(q) for q, c in flags.items()])).one()
        return {q: bool(v) for q, v in zip(flags, row)}
    finally:
        db.close()
        SessionLocal.remove()


def pending(group: str = "fast") -> dict:
    """{queue: may have work}. Never raises. Blocking: call from a worker thread."""
    ttl = _ttl()
    if ttl <= 0:
        return dict.fromkeys(QUEUES[group], True)
    with _lock:
        hit = _last.get(group)
        if hit is None or time.monotonic() - hit[0] >= ttl:
            try:
                hit = _last[group] = (time.monotonic(), _read(group))
            except Exception:  # noqa: BLE001
                log.warning("work check failed; reading every queue", exc_info=True)
                return dict.fromkeys(QUEUES[group], True)
        return dict(hit[1])


def reset() -> None:
    with _lock:
        _last.clear()
