"""'Your group has been quiet' DMs to group owners, with a hard cap.

What used to happen: check_inactive_groups ran every day and decided a group
was quiet by looking at MessageBuffer. That table is only filled when AI
message storage + AI digest are both on, and it is purged after 48 hours, so
almost every group looked silent and owners got the same DM every single day.

The protocol now:
  * "Activity" is the newest of: TelegramGroup.last_activity (official bot),
    member last_message_at (official and custom bots), MessageBuffer rows.
  * A group is quiet after QUIET_DAYS without activity.
  * At most MAX_NUDGES reminders per quiet spell, at least GAP_DAYS apart.
  * Any new activity in the group starts a fresh spell (the count goes back
    to zero). Until then, no more reminders.
  * The count is derived from BotDMMessage rows tagged
    "inactive_group_nudge:<group id>" sent after the last activity, so there
    is no extra state to keep in sync.
  * Text is written by the owner's AI (their key, or platform AI within plan
    limits). If that is unavailable, a hand-written template is used.

Kill switch: INACTIVE_GROUP_NUDGES=off stops every reminder (no deploy).
Tuning:      INACTIVE_NUDGE_MAX (1-5, default 3), INACTIVE_NUDGE_GAP_DAYS
             (default 7), INACTIVE_NUDGE_AI=off for templates only.
"""
from __future__ import annotations

import logging
import os
import re
import time as _time
from datetime import datetime, timedelta

_log = logging.getLogger(__name__)

QUIET_DAYS = 7
INTENT_PREFIX = "inactive_group_nudge:"
LEGACY_INTENT = "inactive_group_nudge"
AI_CALLS_PER_RUN = 25          # keeps the daily job well inside its timeout
AI_SECONDS_PER_RUN = 120       # the job is killed at 300s; templates after this
SLACK = timedelta(hours=2)


def _env_int(name, default, lo, hi):
    try:
        return max(lo, min(hi, int(os.environ.get(name, default))))
    except (TypeError, ValueError):
        return default


def max_nudges() -> int:
    return _env_int("INACTIVE_NUDGE_MAX", 3, 1, 5)


def gap_days() -> int:
    return _env_int("INACTIVE_NUDGE_GAP_DAYS", 7, 1, 60)


def enabled() -> bool:
    return os.environ.get("INACTIVE_GROUP_NUDGES", "on").strip().lower() not in ("off", "0", "false", "no")


def ai_enabled() -> bool:
    return os.environ.get("INACTIVE_NUDGE_AI", "on").strip().lower() not in ("off", "0", "false", "no")


# ── decision (pure) ──────────────────────────────────────────────────────────

def decide(now, last_activity, sent_times, *, max_n=None, gap=None):
    """Return the reminder number to send now (1-based), or None.

    last_activity: newest activity in the group (or link time if it never had any).
    sent_times:    when earlier reminders for this group were sent (any order).
    """
    max_n = max_n or max_nudges()
    gap = gap or gap_days()
    if last_activity is None:
        return None
    if now - last_activity < timedelta(days=QUIET_DAYS):
        return None
    # Only reminders sent after the last activity belong to this quiet spell.
    spell = sorted(t for t in sent_times if t and t > last_activity)
    if len(spell) >= max_n:
        return None
    # The job runs once a day and each send is logged a few seconds after the
    # run starts, so allow slack or "7 days later" would slip to day 8.
    if spell and now - spell[-1] < timedelta(days=gap) - SLACK:
        return None
    return len(spell) + 1


# ── activity lookup ──────────────────────────────────────────────────────────

def group_last_activity(tg):
    """Newest sign of life for a TelegramGroup, falling back to when it was linked."""
    from sqlalchemy import func
    from .models import db, OfficialMember, Member, Group, MessageBuffer

    gid = tg.telegram_group_id
    seen = [tg.last_activity]
    for query in (
        db.session.query(func.max(OfficialMember.last_message_at))
          .filter(OfficialMember.telegram_group_id == gid),
        db.session.query(func.max(Member.last_message_at))
          .join(Group, Member.group_id == Group.id)
          .filter(Group.telegram_group_id == gid),
        db.session.query(func.max(MessageBuffer.created_at))
          .filter(MessageBuffer.telegram_group_id == gid),
    ):
        try:
            seen.append(query.scalar())
        except Exception as exc:   # one bad source must not hide the others
            _log.debug("activity lookup failed for %s: %s", gid, exc)
            db.session.rollback()
    seen = [t for t in seen if t]
    if seen:
        return max(seen)
    return tg.linked_at or tg.created_at


# ── message text ─────────────────────────────────────────────────────────────

_MD = re.compile(r"[*_`\[\]]")


def _plain(s: str) -> str:
    """Strip Telegram-Markdown control characters so the DM can't fail to parse."""
    return _MD.sub("", s or "").strip()


_TEMPLATES = [
    "👋 *{title}* has been quiet for {days} days.\n\n"
    "A small nudge often gets people talking again:\n"
    "• Ask a quick question your members can answer in one line\n"
    "• Post a poll about what they'd like to see next\n\n"
    "If nothing shows up even after posting, check that the bot is still an admin in the group.",

    "💬 Still quiet in *{title}* ({days} days now).\n\n"
    "Ideas that usually work:\n"
    "• Share a short update or behind-the-scenes note\n"
    "• Start a weekly thread, like \"what are you working on?\"\n"
    "• Welcome the newest members by name",

    "📣 Last reminder: *{title}* has had no messages for {days} days.\n\n"
    "• Pin a fresh announcement or plan\n"
    "• Run a quiz or a small giveaway to bring people back",
]

_AI_SYSTEM = (
    "You write short, friendly Telegram DMs to the owner of an online community "
    "that has gone quiet. Plain text only: no markdown, no asterisks, no "
    "underscores, at most one emoji. Never invent facts about the community."
)


def _ai_body(owner, title, days, n, max_n):
    from .assistant.ai_key_resolver import get_workspace_ai_key
    from .assistant.handlers._ai import call_ai_text

    key = get_workspace_ai_key(owner)          # raises when plan/quota says no
    if not key or not key.get("api_key"):
        return None
    tone = ("a gentle first heads-up" if n == 1
            else "the final reminder, calm and not pushy" if n == max_n
            else "a follow-up with fresh ideas")
    prompt = (
        f"Community name: {title}\nDays without messages: {days}\n"
        f"This is reminder {n} of {max_n}: {tone}.\n\n"
        "Write the DM in under 450 characters: one opening line saying it has been "
        "quiet, then 2 or 3 concrete, low-effort ideas to restart conversation "
        "(for example a poll, a question, an update, a weekly thread), each on its "
        "own line starting with '• '. Return only the message."
    )
    return call_ai_text(key, _AI_SYSTEM, prompt)   # compose() cleans and length-checks it


def compose(owner, tg, days, n, max_n, *, use_ai=True):
    """Return (text, source) for reminder n of max_n."""
    title = _plain(tg.title) or "your group"
    body, source = None, "template"
    if use_ai and ai_enabled():
        try:
            body = _plain(_ai_body(owner, title, days, n, max_n))[:600]
            if len(body) >= 40:
                body = f"*{title}*\n\n{body}"
                source = "ai"
            else:
                body = None
        except Exception as exc:
            body = None
            _log.info("inactivity nudge AI unavailable for group %s: %s", tg.id, exc)
    if not body:
        body = _TEMPLATES[min(n, len(_TEMPLATES)) - 1].format(title=title, days=days)
    if n >= max_n:
        footer = "I won't send more of these until the group is active again."
    else:
        footer = (f"Reminder {n} of {max_n}. After {max_n} I'll stop until the group "
                  "is active again.")
    return f"{body}\n\n_{footer}_", source


# ── job ──────────────────────────────────────────────────────────────────────

def run(send_dm, now=None) -> int:
    """Send due reminders. send_dm(telegram_user_id, text) -> bool. Returns count sent."""
    if not enabled():
        return 0
    from .models import db, User, TelegramGroup, BotDMMessage

    now = now or datetime.utcnow()
    max_n = max_nudges()
    ai_budget = AI_CALLS_PER_RUN
    started = _time.monotonic()
    sent = 0

    groups = TelegramGroup.query.filter_by(is_disabled=False, bot_status="active").all()
    for tg in groups:
        try:
            if not tg.owner_user_id:
                continue
            last = group_last_activity(tg)
            if last is None or now - last < timedelta(days=QUIET_DAYS):
                continue
            owner = User.query.get(tg.owner_user_id)
            if not owner or not owner.telegram_user_id:
                continue

            intent = f"{INTENT_PREFIX}{tg.id}"
            rows = BotDMMessage.query.filter(
                BotDMMessage.user_id == owner.id,
                BotDMMessage.created_at > last,
                db.or_(
                    BotDMMessage.intent == intent,
                    # Sent before this protocol: no group id, but the title is in the text.
                    db.and_(BotDMMessage.intent == LEGACY_INTENT,
                            BotDMMessage.content.contains(f"*{tg.title}*", autoescape=True)),
                ),
            ).all()
            n = decide(now, last, [r.created_at for r in rows], max_n=max_n)
            if n is None:
                continue

            days = max(QUIET_DAYS, (now - last).days)
            ai_ok = ai_budget > 0 and _time.monotonic() - started < AI_SECONDS_PER_RUN
            text, source = compose(owner, tg, days, n, max_n, use_ai=ai_ok)
            if source == "ai":
                ai_budget -= 1
            if not send_dm(owner.telegram_user_id, text):
                continue   # not counted: the owner never saw it
            db.session.add(BotDMMessage(user_id=owner.id, direction="out",
                                        content=text, intent=intent, created_at=now))
            db.session.commit()
            sent += 1
        except Exception as exc:
            db.session.rollback()
            _log.warning("inactivity nudge: group %s failed: %s", getattr(tg, "id", "?"), exc)
    return sent
